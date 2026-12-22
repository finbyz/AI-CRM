"""youtube_analysis Flow job: inputs reach the message, the result is saved as before, a failure is handled."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from ai_crm.flow_jobs.youtube_analysis import SCHEMA, TASK, agents
from ai_crm.social_media.doctype.youtube_videos.youtube_workflow.services import video_processor
from ai_crm.social_media.doctype.youtube_videos.youtube_workflow.services.ai_service import analyze_video

BRIDGE = "finbyzai.hub.flow_tasks.flow_bridge"
PROCESSOR = "ai_crm.social_media.doctype.youtube_videos.youtube_workflow.services.video_processor"


def flow_run(output):
	return frappe._dict(name="RUN-1", session="SES-1", status="Completed", output=output)


class TestYouTubeAnalysisTask(FrappeTestCase):
	def run_task(self, outputs, **kwargs):
		"""analyze_video with the Flow server mocked. Returns (result, run_and_wait mock)."""
		with (
			patch("finbyzai.hub.flow_tasks.run_as_user", return_value="flow@example.com"),
			patch(f"{BRIDGE}.new_job_session", return_value="SES-1") as session,
			patch(f"{BRIDGE}.run_and_wait", side_effect=[flow_run(o) for o in outputs]) as run,
		):
			result = analyze_video(**kwargs)
		self.session = session
		return result, run

	def test_agent_declaration(self):
		"""Verify that the hook declares one Haiku agent whose fixed text holds the schema, not run data."""
		(agent,) = agents()
		self.assertEqual(agent.name, "ai_crm/youtube_analysis")
		self.assertEqual(agent.app, "ai_crm")
		self.assertEqual(agent.model, "anthropic/claude-haiku-5-5")
		self.assertIn('"is_related"', agent.instructions)
		self.assertNotIn("{{", agent.instructions)
		self.assertEqual(SCHEMA["required"], ["is_related", "reasoning"])

	def test_inputs_reach_the_message(self):
		"""Verify that title, description, relevance criteria and the tracker reference reach the run."""
		result, run = self.run_task(
			['{"is_related": true, "reasoning": "Practical ERPNext how-to."}'],
			video_title="Frappe tutorial <b>part 2</b>",
			video_description="Step by step build",
			relevance_prompt="Only include implementation tutorials",
			tracker_name="YT-VID-1",
		)

		self.assertEqual(result, {"success": True, "is_related": 1, "reasoning": "Practical ERPNext how-to."})
		agent, message = run.call_args.args
		self.assertEqual(agent, "ai_crm/youtube_analysis")
		self.assertIn("Video title:\nFrappe tutorial <b>part 2</b>", message)
		self.assertIn("Relevance criteria:\nOnly include implementation tutorials", message)
		self.assertIn("Video description:\nStep by step build", message)
		self.assertEqual(run.call_args.kwargs["reference_doctype"], "YouTube Videos")
		self.assertEqual(run.call_args.kwargs["reference_name"], "YT-VID-1")
		self.assertEqual(run.call_args.kwargs["timeout"], TASK.timeout)
		self.assertEqual(run.call_count, 1)

	def test_empty_description_and_not_related(self):
		"""Verify that a missing description is sent as None and a false answer becomes 0."""
		result, run = self.run_task(
			['```json\n{"is_related": false, "reasoning": "Too thin."}\n```'],
			video_title="Vlog",
			video_description=None,
		)

		self.assertEqual(result, {"success": True, "is_related": 0, "reasoning": "Too thin."})
		self.assertTrue(run.call_args.args[1].endswith("Video description:\nNone"))
		self.assertIsNone(run.call_args.kwargs["reference_doctype"])

	def test_invalid_answer_is_repaired_once(self):
		"""Verify that a reply missing a field gets one repair turn in the same session."""
		result, run = self.run_task(
			['{"is_related": true}', '{"is_related": true, "reasoning": "Clear AI agents explainer."}'],
			video_title="AI agents",
			video_description="Explainer",
		)

		self.assertTrue(result["success"])
		self.assertEqual(result["reasoning"], "Clear AI agents explainer.")
		self.assertEqual(run.call_count, 2)
		self.assertEqual(run.call_args.kwargs["session"], "SES-1")

	def test_failure_is_reported_not_raised(self):
		"""Verify that a failed run returns success False with the reason and writes an Error Log."""
		with (
			patch("finbyzai.hub.flow_tasks.run_as_user", return_value="flow@example.com"),
			patch(f"{BRIDGE}.new_job_session", return_value="SES-1"),
			patch(f"{BRIDGE}.run_and_wait", side_effect=RuntimeError("model down")),
			patch("frappe.log_error") as log_error,
		):
			result = analyze_video("Title", "Description")

		self.assertEqual(result, {"success": False, "is_related": 0, "reasoning": "Analysis failed: model down"})
		log_error.assert_called_once()

	def test_answer_that_stays_invalid_is_a_failure(self):
		"""Verify that two invalid replies end as a handled failure."""
		with patch("frappe.log_error"):
			result, run = self.run_task(["not json", "still not json"], video_title="T", video_description="D")

		self.assertFalse(result["success"])
		self.assertEqual(result["is_related"], 0)
		self.assertTrue(result["reasoning"].startswith("Analysis failed:"))
		self.assertEqual(run.call_count, 2)


class TestVideoProcessorSavesResult(FrappeTestCase):
	def process(self, analysis):
		video = frappe._dict(
			name="row-1", parent="YT-VID-1", video_id="abc", title="T", description="D", last_analyzed_on=None
		)
		tracker = frappe._dict(videos=[video])
		settings = frappe._dict(relevance_prompt="AI topics")
		with (
			patch(f"{PROCESSOR}.frappe.get_doc", return_value=tracker),
			patch(f"{PROCESSOR}.frappe.get_single", return_value=settings),
			patch(f"{PROCESSOR}.analyze_video", return_value=analysis) as analyze,
			patch(f"{PROCESSOR}.frappe.db.set_value") as set_value,
			patch(f"{PROCESSOR}.check_and_update_tracker_completion") as completion,
		):
			video_processor.process_video_workflow("YT-VID-1", "abc")
		completion.assert_called_once_with("YT-VID-1")
		return analyze, set_value

	def test_result_is_saved_on_the_video_row(self):
		"""Verify that the row gets is_related, reasoning and the analysed time, with the tracker as reference."""
		analyze, set_value = self.process({"success": True, "is_related": 1, "reasoning": "Good angle"})

		self.assertEqual(
			analyze.call_args.kwargs,
			{"video_title": "T", "video_description": "D", "relevance_prompt": "AI topics", "tracker_name": "YT-VID-1"},
		)
		doctype, name, values = set_value.call_args.args
		self.assertEqual((doctype, name), ("YouTube Video", "row-1"))
		self.assertEqual(values["is_related"], 1)
		self.assertEqual(values["analysis_reasoning"], "Good angle")
		self.assertTrue(values["last_analyzed_on"])

	def test_failed_analysis_keeps_the_reason(self):
		"""Verify that a failed analysis stores its reason and marks the row processed, not related."""
		_, set_value = self.process({"success": False, "is_related": 0, "reasoning": "Analysis failed: model down"})

		values = set_value.call_args.args[2]
		self.assertEqual(values["analysis_reasoning"], "Analysis failed: model down")
		self.assertTrue(values["last_analyzed_on"])
		self.assertNotIn("is_related", values)
