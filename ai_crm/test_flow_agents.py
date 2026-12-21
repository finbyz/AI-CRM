from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from ai_crm import flow_agents


class TestFlowAgents(IntegrationTestCase):
	KB = "Test website"

	def declared(self, kb=KB):
		with patch.object(flow_agents, "Knowledge", lambda title: SimpleNamespace(name=title)), patch.object(
			flow_agents, "_chat_settings", lambda: (kb, "Test Company")
		):
			return {agent.name: agent for agent in flow_agents.agents()}

	def test_person_research_reads_public_pages_without_a_card(self):
		agent = self.declared()["ai_crm/person_research"]
		self.assertEqual({t.name for t in agent.tools}, {"web_search", "web_fetch"})
		self.assertTrue(agent.auto_approve)
		self.assertFalse(agent.public)
		self.assertIn("linkedin_profile", agent.instructions)

	def test_chat_agent_uses_the_website_knowledge_base_and_the_transcript_tool(self):
		agent = self.declared()["ai_crm/chat_agent"]
		self.assertEqual([t.name for t in agent.tools], ["get_youtube_video_transcription"])
		self.assertEqual(agent.knowledge[0].name, self.KB)
		self.assertIn("Test Company", agent.instructions)
		self.assertFalse(agent.auto_approve)

	def test_chat_agent_is_not_declared_without_a_knowledge_base_setting(self):
		self.assertEqual(list(self.declared(kb="")), ["ai_crm/person_research"])

	def test_chat_agent_is_not_declared_without_its_knowledge_base(self):
		def refuse(title):
			frappe.throw("Set an embedding model in Flow Knowledge Settings")

		with patch.object(flow_agents, "Knowledge", refuse), patch.object(frappe, "log_error"), patch.object(
			flow_agents, "_chat_settings", lambda: (self.KB, "")
		):
			self.assertEqual([a.name for a in flow_agents.agents()], ["ai_crm/person_research"])
