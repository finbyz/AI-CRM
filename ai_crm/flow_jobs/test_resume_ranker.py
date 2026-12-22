"""resume_ranker Flow jobs: inputs reach the message, the result is saved as before, a failure is handled."""

import json
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import IntegrationTestCase

from ai_crm.flow_jobs.resume_ranker import SCHEMA, SKILLS_TASK, TASK, agents
from ai_crm.resume_ranker import api
from finbyzai.hub.functions import FunctionError

BRIDGE = "finbyzai.hub.flow_tasks.flow_bridge"
API = "ai_crm.resume_ranker.api"

RANKING = {
	"overall_score": 60,
	"skill_scores": [
		{"skill_name": "Python", "score": 80, "reason": "Used Python for 4 years on 3 projects"},
		{"skill_name": "ERPNext", "score": 40, "reason": "x" * 200},
	],
	"matched_skills_count": 1,
	"total_required_skills": 2,
	"skill_match_percentage": 50.0,
	"feedback": "Strong Python, light ERPNext.",
	"has_erpnext_experience": True,
	"has_erp_experience": True,
}


def flow_run(output):
	return frappe._dict(name="RUN-1", session="SES-1", status="Completed", output=output)


def opening(skills=("Python", "ERPNext"), **fields):
	doc = MagicMock()
	doc.name = "OPEN-1"
	doc.required_skills = [frappe._dict(skill=s) for s in skills]
	doc.designation = fields.get("designation", "Developer")
	doc.small_description = fields.get("small_description", "Build ERP apps")
	doc.description = fields.get("description", "<p>Python and Frappe work</p>")
	doc.skills = fields.get("skills", "Python, SQL")
	return doc


class TestResumeRankerTask(IntegrationTestCase):
	def flow(self, outputs):
		"""The Flow server mocked: each output is the answer of one run."""
		return (
			patch("finbyzai.hub.flow_tasks.run_as_user", return_value="flow@example.com"),
			patch(f"{BRIDGE}.new_job_session", return_value="SES-1"),
			patch(f"{BRIDGE}.run_and_wait", side_effect=[flow_run(o) for o in outputs]),
		)

	def rank(self, outputs, job_opening=None):
		"""_rank_applicant on a fake applicant. Returns (return value, run_and_wait mock, _save_ranking mock)."""
		applicant = frappe._dict(name="HR-APP-1", job_title="OPEN-1", resume_attachment="/private/files/cv.pdf")
		docs = {"Job Applicant": applicant, "Job Opening": job_opening or opening(), "File": frappe._dict(name="FILE-1")}
		run_as, session, run = self.flow(outputs)
		with (
			run_as,
			session,
			run as run_mock,
			patch(f"{API}.frappe.get_doc", side_effect=lambda doctype, name=None: docs[doctype]),
			patch(f"{API}.get_verified_resume_file", return_value="FILE-1"),
			patch(f"{API}._read_resume_text", return_value="Worked 4 years with {{ Python }} at Acme"),
			patch(f"{API}._save_ranking") as save,
			patch(f"{API}.frappe.log_error") as log_error,
		):
			result = api._rank_applicant("HR-APP-1")
		self.log_error = log_error
		return result, run_mock, save

	def test_agent_declarations(self):
		"""Verify that the hook declares both Haiku agents with the schema in the fixed text and no run data."""
		ranker, extractor = agents()
		self.assertEqual((ranker.name, extractor.name), ("ai_crm/resume_ranker", "ai_crm/job_skills_extractor"))
		for agent in (ranker, extractor):
			self.assertEqual(agent.app, "ai_crm")
			self.assertEqual(agent.model, "anthropic/claude-haiku-5-5")
			self.assertNotIn("{{", agent.instructions)
		self.assertIn('"skill_scores"', ranker.instructions)
		self.assertIn('"skills"', extractor.instructions)
		self.assertEqual(set(SCHEMA["required"]), set(SCHEMA["properties"]))

	def test_ranking_inputs_reach_the_message(self):
		"""Verify that the resume text, the skills and the applicant reference reach the run unchanged."""
		result, run, save = self.rank([json.dumps(RANKING)])

		self.assertTrue(result)
		agent, message = run.call_args.args
		self.assertEqual(agent, "ai_crm/resume_ranker")
		self.assertIn("Resume Content:\nWorked 4 years with {{ Python }} at Acme", message)
		self.assertIn("Required Skills (comma-separated):\nPython,ERPNext", message)
		self.assertEqual(run.call_args.kwargs["reference_doctype"], "Job Applicant")
		self.assertEqual(run.call_args.kwargs["reference_name"], "HR-APP-1")
		applicant, ranking, score = save.call_args.args
		self.assertEqual(ranking.skill_scores[0].skill_name, "Python")
		self.assertAlmostEqual(score, (80 + 40 * 0.95) / 1.95)

	def test_ranking_is_saved_as_before(self):
		"""Verify that the answer fills the same Job Applicant fields, with long reasons cut to 140."""
		from finbyzai.hub.functions import as_attributes

		applicant = frappe.new_doc("Job Applicant")
		api._apply_ranking(applicant, as_attributes(RANKING), 59.5)

		self.assertEqual(applicant.ai_feedback, "Strong Python, light ERPNext.")
		self.assertEqual(applicant.ai_overall_score, 60)
		self.assertEqual(applicant.skill_match_percentage, 50.0)
		self.assertEqual(applicant.matched_skills_count, 1)
		self.assertEqual(applicant.total_required_skills, 2)
		self.assertEqual((applicant.erpnext_experiance, applicant.erp_experiance), (1, 1))
		self.assertEqual(applicant.score, 59.5)
		self.assertEqual([(r.skill, r.score) for r in applicant.skill_score], [("Python", 80), ("ERPNext", 40)])
		self.assertEqual(len(applicant.skill_score[1].reason), 140)

	def test_apply_ranking_tolerates_missing_fields(self):
		"""Verify that _apply_ranking itself still copes with missing summary fields, flags off."""
		from finbyzai.hub.functions import as_attributes

		applicant = frappe.new_doc("Job Applicant")
		api._apply_ranking(applicant, as_attributes({"overall_score": 0, "skill_scores": [], "feedback": "None"}), 0)

		self.assertEqual((applicant.erpnext_experiance, applicant.erp_experiance), (0, 0))
		self.assertIsNone(applicant.matched_skills_count)

	def test_invalid_answer_is_repaired_once_in_the_same_session(self):
		"""Verify that a broken first answer gets one repair run and the repaired ranking is saved."""
		result, run, save = self.rank(["Here you go", json.dumps(RANKING)])

		self.assertTrue(result)
		self.assertEqual(run.call_count, 2)
		self.assertEqual(run.call_args.kwargs["session"], "SES-1")
		save.assert_called_once()

	def test_answer_without_the_erp_flags_is_sent_back(self):
		"""Verify that an answer missing an ERP flag is repaired instead of saving the flag as off."""
		partial = {k: v for k, v in RANKING.items() if k != "has_erpnext_experience"}
		result, run, save = self.rank([json.dumps(partial), json.dumps(RANKING)])

		self.assertEqual(run.call_count, 2)
		self.assertIn("has_erpnext_experience", run.call_args.args[1])
		self.assertTrue(save.call_args.args[1].has_erpnext_experience)

	def test_answer_that_stays_invalid_raises_and_saves_nothing(self):
		"""Verify that two invalid answers fail the job (as the old engine did) without saving."""
		bad = json.dumps({"overall_score": 500, "skill_scores": [], "feedback": "x"})
		with self.assertRaises(FunctionError):
			self.rank([bad, bad])

	def test_opening_without_skills_is_extracted_first(self):
		"""Verify that ranking fills an opening's missing skills through the extractor task, then ranks."""
		job_opening = opening(skills=())

		def fill():
			job_opening.required_skills = [frappe._dict(skill="Python"), frappe._dict(skill="ERPNext")]

		job_opening.reload.side_effect = fill
		result, run, save = self.rank(['{"skills": ["Python", "ERPNext"]}', json.dumps(RANKING)], job_opening)

		self.assertTrue(result)
		first, second = run.call_args_list
		self.assertEqual(first.args[0], "ai_crm/job_skills_extractor")
		self.assertEqual(first.kwargs["reference_doctype"], "Job Opening")
		self.assertEqual(second.args[0], "ai_crm/resume_ranker")
		job_opening.save.assert_called_once()

	def test_skill_extraction_inputs_and_save(self):
		"""Verify that all four opening fields reach the message and the skills are saved on the opening."""
		job_opening = opening(skills=())
		run_as, session, run = self.flow(['{"skills": ["Python", "SQL", "Frappe"]}'])
		with run_as, session, run as run_mock:
			skills = api._extract_and_save_skills(job_opening)

		self.assertEqual(skills, ["Python", "SQL", "Frappe"])
		agent, message = run_mock.call_args.args
		self.assertEqual(agent, SKILLS_TASK.agent_name)
		self.assertIn("1. Designation: Developer", message)
		self.assertIn("2. Small Description: Build ERP apps", message)
		self.assertIn("3. Full Description: <p>Python and Frappe work</p>", message)
		self.assertIn("4. Skills Section: Python, SQL", message)
		self.assertEqual(run_mock.call_args.kwargs["reference_name"], "OPEN-1")
		self.assertEqual(
			[c.args for c in job_opening.append.call_args_list],
			[("required_skills", {"skill": s}) for s in ("Python", "SQL", "Frappe")],
		)
		job_opening.save.assert_called_once()

	def test_buttons_enqueue_instead_of_waiting(self):
		"""Verify that both whitelisted methods only queue a job for the asking user."""
		with patch(f"{API}.frappe.has_permission"), patch(f"{API}.frappe.enqueue") as enqueue:
			self.assertEqual(api.analyze_candidate("HR-APP-1"), {"success": True, "queued": True})
			self.assertEqual(api.extract_skills_from_job_opening("OPEN-1"), {"success": True, "queued": True})

		analyze, extract = enqueue.call_args_list
		self.assertEqual(analyze.args[0], f"{API}.analyze_candidate_job")
		self.assertEqual(analyze.kwargs["applicant_name"], "HR-APP-1")
		self.assertEqual(extract.args[0], f"{API}.extract_skills_job")
		self.assertEqual(extract.kwargs["notify_user"], frappe.session.user)
		for path in (analyze.args[0], extract.args[0]):
			self.assertTrue(callable(frappe.get_attr(path)))

	def test_button_jobs_tell_the_user(self):
		"""Verify that the button jobs publish success, and a failure is logged and published, not raised."""
		with (
			patch(f"{API}._rank_applicant", return_value=True),
			patch(f"{API}.frappe.db.commit"),
			patch(f"{API}.frappe.publish_realtime") as publish,
		):
			api.analyze_candidate_job("HR-APP-1", "hr@example.com")
		publish.assert_called_once_with(
			api.ANALYZE_EVENT, {"applicant": "HR-APP-1", "success": True}, user="hr@example.com"
		)

		with (
			patch(f"{API}._rank_applicant", side_effect=FunctionError("no valid JSON")),
			patch(f"{API}.frappe.db.rollback"),
			patch(f"{API}.frappe.log_error") as log_error,
			patch(f"{API}.frappe.publish_realtime") as publish,
		):
			api.analyze_candidate_job("HR-APP-1", "hr@example.com")
		log_error.assert_called_once()
		self.assertFalse(publish.call_args.args[1]["success"])

		with (
			patch(f"{API}.frappe.get_doc"),
			patch(f"{API}._extract_and_save_skills", side_effect=FunctionError("no valid JSON")),
			patch(f"{API}.frappe.db.rollback"),
			patch(f"{API}.frappe.log_error"),
			patch(f"{API}.frappe.publish_realtime") as publish,
		):
			api.extract_skills_job("OPEN-1", "hr@example.com")
		event, data = publish.call_args.args
		self.assertEqual(event, api.SKILLS_EVENT)
		self.assertEqual((data["success"], data["job_opening"]), (False, "OPEN-1"))
