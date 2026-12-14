import base64
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from ai_crm import flow_tools

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
IMAGE_LLM = "openrouter/google/gemini-2.5-flash-image"


class TestAICRMFlowTools(IntegrationTestCase):
	def setUp(self):
		frappe.db.set_single_value("FinByzAI Hub Settings", "kill_switch", 0)
		frappe.db.delete("AI Budget")

	def test_video_id(self):
		self.assertEqual(flow_tools.extract_video_id("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
		with self.assertRaises(ValueError):
			flow_tools.extract_video_id("https://example.com/watch")

	def test_email_image_is_logged_and_saved(self):
		if not frappe.db.get_value("LLM", IMAGE_LLM, "supports_image_generation"):
			self.skipTest(f"{IMAGE_LLM} is not an image LLM here")
		from finbyzai.hub import registry

		registry.sync_prompt("ai_crm", flow_tools.prompts()[0])
		registry.sync_function("ai_crm", flow_tools.functions()[0])
		function = frappe.get_doc("AI Function", "email_image")
		self.assertEqual((function.kind, function.image_llm, function.enabled), ("Image", IMAGE_LLM, 1))
		reply = SimpleNamespace(data=[SimpleNamespace(b64_json=PNG, url=None)], usage=None, _hidden_params={})
		with patch("litellm.image_generation", return_value=reply) as call:
			result = flow_tools.generate_email_image.func("A navy office desk", ctx=None)
		self.assertEqual(call.call_args.kwargs["model"], IMAGE_LLM)
		self.assertEqual(call.call_args.kwargs["prompt"], "A navy office desk")
		file = frappe.get_doc("File", {"file_url": result["file_url"]})
		self.assertEqual(file.is_private, 0)
		self.assertEqual(frappe.db.get_value("AI Call", result["ai_call"], ["model", "status"]), (IMAGE_LLM, "Success"))

	def test_guest_cannot_generate_images(self):
		frappe.set_user("Guest")
		try:
			result = flow_tools.generate_email_image.func("anything", ctx=None)
		finally:
			frappe.set_user("Administrator")
		self.assertIn("error", result)

	def test_image_function_never_gets_a_chat_model(self):
		from finbyzai.hub import registry

		registry.sync_prompt("ai_crm", {"name": "hubtest_image", "system": "", "user": "{{ prompt }}"})
		registry.sync_function(
			"ai_crm", {"name": "hubtest_image", "kind": "Image", "prompt": "hubtest_image", "image_models": ["no-such-llm"]}
		)
		function = frappe.get_doc("AI Function", "hubtest_image")
		self.assertFalse(function.model)
		self.assertFalse(function.image_llm)
		self.assertEqual(function.enabled, 0)


class TestTranscriptTool(IntegrationTestCase):
	"""The tool reads the dict that transcript_service.fetch_transcript returns."""

	MODULE = "ai_crm.social_media.doctype.youtube_videos.youtube_workflow.services.transcript_service.fetch_transcript"

	def test_the_service_still_takes_interactive(self):
		import inspect

		from ai_crm.social_media.doctype.youtube_videos.youtube_workflow.services import transcript_service

		self.assertIn("interactive", inspect.signature(transcript_service.fetch_transcript).parameters)

	def test_transcript_is_returned_and_the_caller_waits_for_a_slot(self):
		with patch(self.MODULE, return_value={"success": True, "transcript": "hello world"}) as fetch:
			result = flow_tools.get_youtube_video_transcription.func("https://youtu.be/dQw4w9WgXcQ", ctx=None)
		fetch.assert_called_once_with("dQw4w9WgXcQ", interactive=True)
		self.assertEqual(result, {"video_id": "dQw4w9WgXcQ", "transcript": "hello world"})

	def test_a_deferred_fetch_gives_the_reason(self):
		reply = {"success": False, "transcript": "", "deferred": True, "retryable": True, "error": "cooling down"}
		with patch(self.MODULE, return_value=reply):
			result = flow_tools.get_youtube_video_transcription.func("dQw4w9WgXcQ", ctx=None)
		self.assertEqual(result, {"video_id": "dQw4w9WgXcQ", "error": "cooling down"})

	def test_a_bad_link_is_an_error_not_a_crash(self):
		self.assertIn("error", flow_tools.get_youtube_video_transcription.func("https://example.com/x", ctx=None))


class TestSocialMediaImage(IntegrationTestCase):
	def test_the_function_takes_the_old_agents_model_and_the_callers_query(self):
		(email, social) = flow_tools.functions()
		prompts = {p["name"]: p for p in flow_tools.prompts()}
		self.assertEqual(social["kind"], "Image")
		self.assertEqual(social["image_models"][0], "openrouter/google/gemini-3.1-flash-image")
		self.assertEqual(prompts["social_media_image"]["user"], "{{ query }}")
		self.assertEqual(email["name"], "email_image")
