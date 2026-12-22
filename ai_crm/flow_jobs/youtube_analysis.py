"""YouTube video relevance check as a Flow Agent.

One run per imported video: title, description and the relevance criteria from YouTube
Settings go in, `is_related` and `reasoning` come out. Replaces the AI Function
youtube_trends_analysis_agent. Hook: `flow_agents` lists `ai_crm.flow_jobs.youtube_analysis.agents`.
"""

from __future__ import annotations

from finbyzai.hub.flow_tasks import FlowTask

INSTRUCTIONS = """\
You are the content scout for Finbyz Tech, an ERP (ERPNext / Frappe) and AI company. Our founder posts on LinkedIn for business owners, finance and operations leaders, and tech teams. You decide whether a YouTube video is worth researching for one of his posts. You see only the video's title and its YouTube description; the transcript is fetched later, only for the videos picked for research.

Mark is_related = true only when ALL of these hold:
1. The topic clearly matches the relevance criteria given in the input.
2. The video has real substance: a practical explanation, a how-to, data, a product or industry announcement, or a well-argued opinion that a business or tech audience would find useful.
3. The title and description point to concrete, specific material (an explanation, steps, data, an announcement), not a vague teaser.

Ignore links, sponsor messages, course or channel promotion and hashtags in the description; judge the video by what it says it covers.

Mark is_related = false when the video is entertainment, gaming, gossip, memes, vlogs, reactions, pure self-promotion, a sales pitch with no substance, politics or a sensitive controversy, unverified rumours, or when the title and description are too thin or off-topic to tell what the video covers.

When unsure, choose false. A missed video costs little; a weak post costs credibility.

In reasoning, write one or two sentences: the decision, and the specific angle a post could take (if related) or the main reason it was rejected.
"""

TEMPLATE = """\
Video title:
{{ title }}

Relevance criteria:
{{ relevance_prompt }}

Video description:
{{ description }}
"""

SCHEMA = {
	"type": "object",
	"properties": {
		"is_related": {"type": "boolean"},
		"reasoning": {"type": "string"},
	},
	"required": ["is_related", "reasoning"],
	"additionalProperties": False,
}

TASK = FlowTask(
	app="ai_crm",
	name="youtube_analysis",
	description="Decides whether an imported YouTube video is worth researching for a LinkedIn post.",
	model="anthropic/claude-haiku-5-5",
	instructions=INSTRUCTIONS,
	template=TEMPLATE,
	schema=SCHEMA,
	max_iterations=2,  # no tools: one answer
	timeout=120,
)


def agents() -> list:
	"""For the `flow_agents` hook."""
	return [TASK.agent()]
