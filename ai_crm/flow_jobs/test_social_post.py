# Copyright (c) 2026, Finbyz Tech Pvt Ltd and Contributors
# See license.txt

import json
import unittest
from unittest.mock import patch

import frappe

from ai_crm.flow_jobs.social_post import INSTRUCTIONS, TASK
from ai_crm.social_media.doctype.content_hub import generation

FLOW = "finbyzai.hub.flow_tasks.flow_bridge"


def flow_reply(output):
	return frappe._dict(name="RUN-1", session="SES-1", output=output)


class FakePost:
	"""Stands in for a Social Media Post document."""

	def __init__(self):
		self.name = "SMP-T"
		self.credential_type = "LinkedIn Integration"
		self.credential = "Acc"
		self.content = None
		self.status = "Draft"
		self.generation_status = "Queued"
		self.failure_reason = "old"
		self.flags = frappe._dict()
		self.saved = 0

	def db_set(self, field, value, **kwargs):
		setattr(self, field, value)

	def reload(self):
		pass

	def save(self, **kwargs):
		self.saved += 1


class TestSocialPost(unittest.TestCase):
	def hub(self, **values):
		hub = frappe._dict(
			name="CONT-HUB-T", title="Netflix buys an AI studio", target_audience="CFOs",
			source_type="Manual Topic", channel_name="", source_url="",
			research="## Summary\nNetflix paid $587M.", ideas_child_table=[],
		)
		hub.update(values)
		return hub

	def generate(self, post, hub, reply=None, error=None, source=None, history="\n\nEARLIER POSTS"):
		"""Run the background job with the flow server mocked; returns the mocked run_and_wait."""
		with (
			patch.object(generation.frappe, "get_doc", side_effect=[post, hub]),
			patch.object(generation.frappe, "get_single", return_value=frappe._dict(brand_voice="Plain and direct")),
			patch.object(generation, "_get_source_context", return_value=source or frappe._dict()),
			patch.object(generation, "is_own_channel", return_value=False),
			patch.object(generation, "_build_history_message", return_value=history),
			patch.object(generation.frappe, "log_error") as log_error,
			patch("finbyzai.hub.flow_tasks.run_as_user", return_value="flow@example.com"),
			patch(f"{FLOW}.new_job_session", return_value="SES-1"),
			patch(f"{FLOW}.run_and_wait", return_value=reply, side_effect=error) as run,
		):
			generation.generate_post_content(post.name, hub.name, "research-abc", "Focus on CFOs")
		self.log_error = log_error
		return run

	def test_agent_holds_fixed_text_only(self):
		"""Verify that the declared agent has the rules and the answer schema, and nothing of one run."""
		agent = TASK.agent()

		self.assertEqual((agent.name, agent.app), ("ai_crm/social_post", "ai_crm"))
		self.assertEqual(agent.model, "anthropic/claude-sonnet-5-5")
		self.assertIn("ghostwriter for Mukesh", agent.instructions)
		self.assertIn('"required": ["content"]', agent.instructions)
		self.assertNotIn("{{", INSTRUCTIONS)
		self.assertNotIn("knowledge base", INSTRUCTIONS)

	def test_topic_post_sends_every_input_and_saves_the_post(self):
		"""Verify that topic, idea, brand voice, research, extra instruction and history reach the agent."""
		post = FakePost()
		run = self.generate(post, self.hub(), flow_reply(json.dumps({"content": "Line one\nLine two #ERP"})))

		agent_name, message = run.call_args.args
		self.assertEqual(agent_name, "ai_crm/social_post")
		for text in (
			"Platform: LinkedIn", "Topic: Netflix buys an AI studio", "Target audience: CFOs",
			"Idea: Netflix buys an AI studio", "No idea was pre-selected", "Brand voice notes: Brand Voice / Tone: Plain and direct",
			"Netflix paid $587M.", "Extra instructions for this post: Focus on CFOs", "EARLIER POSTS",
		):
			self.assertIn(text, message)
		self.assertNotIn("Source material", message)
		self.assertNotIn("Transcript", message)
		self.assertEqual(run.call_args.kwargs["reference_doctype"], "Social Media Post")
		self.assertEqual(run.call_args.kwargs["reference_name"], "SMP-T")
		self.assertEqual(run.call_args.kwargs["run_as"], "flow@example.com")
		self.assertEqual(post.content, "Line one\nLine two #ERP")
		self.assertEqual((post.generation_status, post.status, post.failure_reason), ("Ready", "Draft", None))
		self.assertEqual(post.saved, 1)

	def test_youtube_post_sends_the_video_material(self):
		"""Verify that a YouTube hub adds the transcript, description and ownership to the message."""
		source = frappe._dict(
			channel_id="UC1", channel_name="Some Channel", views=1200, video_link="https://youtu.be/x",
			description="About ERP rollouts", transcript="We cut closing time from 9 days to 3.",
		)
		run = self.generate(FakePost(), self.hub(source_type="YouTube Video"), flow_reply('{"content": "Post"}'), source=source)

		message = run.call_args.args[1]
		for text in (
			"Source material", "Channel: Some Channel", "Video ownership: Third-party video", "Video link: None",
			"Views: 1200", "About ERP rollouts", "We cut closing time from 9 days to 3.", "Netflix paid $587M.",
		):
			self.assertIn(text, message)
		self.assertLess(message.index("Transcript:"), message.index("Netflix paid $587M."))

	def test_research_text_is_never_run_as_a_template(self):
		"""Verify that braces in the research stay text."""
		run = self.generate(FakePost(), self.hub(research="Use {{ title }} and {% if x %}"), flow_reply('{"content": "Post"}'))

		self.assertIn("Use {{ title }} and {% if x %}", run.call_args.args[1])

	def test_skip_reply_marks_the_post_failed(self):
		"""Verify that a SKIP reply never becomes post content."""
		post = FakePost()
		self.generate(post, self.hub(), flow_reply('{"content": "SKIP: post [1] already made this point"}'))

		self.assertIsNone(post.content)
		self.assertEqual((post.status, post.generation_status), ("Failed", "Failed"))
		self.assertIn("already covered this topic", post.failure_reason)
		self.assertIn("post [1] already made this point", post.failure_reason)

	def test_invalid_reply_is_repaired_once_in_the_same_session(self):
		"""Verify that a reply that is not JSON gets one repair request, then is saved."""
		post = FakePost()
		run = self.generate(post, self.hub(), error=[flow_reply("Here is the post"), flow_reply('{"content": "Fixed"}')])

		self.assertEqual(run.call_count, 2)
		self.assertEqual(run.call_args.kwargs["session"], "SES-1")
		self.assertEqual(post.content, "Fixed")

	def test_failed_run_marks_the_post_failed_and_logs(self):
		"""Verify that a flow failure or an empty post is recorded on the post and in the Error Log."""
		post = FakePost()
		self.generate(post, self.hub(), error=frappe.ValidationError("flow server down"))

		self.assertEqual((post.status, post.generation_status), ("Failed", "Failed"))
		self.assertIn("flow server down", post.failure_reason)
		self.assertIn("SMP-T", self.log_error.call_args.args[1])

		post = FakePost()
		self.generate(post, self.hub(), flow_reply('{"content": ""}'))
		self.assertEqual(post.generation_status, "Failed")
		self.assertIn("empty content", post.failure_reason)
