import re

import frappe
import requests
from frappe import _
from frappe.utils import format_date, getdate, now_datetime, nowdate

from ai_crm.social_media.doctype.youtube_settings.youtube_settings import is_own_channel

OPENROUTER_API_BASE = "https://openrouter.ai/api/v1"
WEB_RESULTS = 8
TRANSCRIPT_LIMIT = 12000
DESCRIPTION_LIMIT = 5000

# Used when the Research Agent has no human message of its own.
DEFAULT_BRIEF = """INPUT (for topic discovery only)

Names to keep out of the output: {channel_name}, {channel_owner_name}

Video title: {video_title}

Published on: {published_date}

Video description:
{description}

Transcript:

{transcript}"""

PAGE_TITLE_RESEARCH_LIMIT = 6000
PAGE_TITLE_PROMPT = """You write headlines for {company}.
Write one original title for a {output_type} built from the research notes given.
- It must read as our own piece: never reuse the source title's wording or structure, and never mention YouTube, a video or a channel.
- Lead with the reader's benefit or the key fact, using the main keyword naturally. Aim for 50 to 65 characters.
- No clickbait, no emojis, no ALL CAPS, no quotes, no trailing period.
Reply with the title only."""


def _company_line():
    """The company the content is written for, from the Brand tab of Content Hub Setting."""
    from ai_crm.social_media.creative.brand import company_context

    return company_context() or "a company website and its readers"


def start_research_for_video(row_name):
    """Create (or reuse) the Content Hub for a relevant video row and queue its research."""
    video = frappe.get_doc("YouTube Video", row_name)
    if video.parenttype != "YouTube Videos":
        frappe.throw(_("Invalid video row"))
    frappe.get_doc("YouTube Videos", video.parent).check_permission("read")

    if video.content_hub and frappe.db.exists("Content Hub", video.content_hub):
        hub = frappe.get_doc("Content Hub", video.content_hub)
    else:
        hub = frappe.get_doc({
            "doctype": "Content Hub",
            "title": video.title,
            "source_type": "YouTube Video",
            "channel_name": video.channel_name or "",
            "source_url": video.video_link,
        })
        hub.insert()
        frappe.db.set_value("YouTube Video", video.name, "content_hub", hub.name)

    if hub.research_status not in ("Completed", "Queued", "Researching"):
        queue_research(hub)
    return {"content_hub": hub.name, "research_status": hub.research_status}


def queue_research(hub):
    hub.check_permission("write")
    if hub.research_status in ("Queued", "Researching"):
        frappe.throw(_("Research is already running for {0}").format(hub.name))
    if not frappe.db.get_single_value("Content Hub Setting", "research_agent"):
        frappe.throw(_("Set a Research Agent in Content Hub Setting first"))

    hub.db_set({"research_status": "Queued", "research_error": None})
    frappe.enqueue(
        run_research,
        queue="long",
        timeout=900,
        enqueue_after_commit=True,
        job_id=f"content-hub-research:{hub.name}",
        deduplicate=True,
        hub_name=hub.name,
        user=frappe.session.user,
    )


def run_research(hub_name, user=None):
    hub = frappe.get_doc("Content Hub", hub_name)
    hub.db_set("research_status", "Researching")
    frappe.db.commit()
    link = frappe.utils.get_link_to_form("Content Hub", hub_name, frappe.utils.escape_html(hub.title))
    try:
        _ensure_video_transcript(hub)
        # db_set, so a user editing the hub meanwhile does not hit a save conflict.
        hub.db_set({
            "research": _research(hub),
            "research_status": "Completed",
            "research_error": None,
            "researched_on": now_datetime(),
        })
        message = _("Research is ready for {0}. Click Generate to create posts.").format(link)
        indicator = "green"
    except Exception as error:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), f"Content Hub research failed: {hub_name}")
        frappe.db.set_value(
            "Content Hub", hub_name, {"research_status": "Failed", "research_error": str(error)[:500]}
        )
        message = _("Research failed for {0}: {1}").format(link, frappe.utils.escape_html(str(error)[:200]))
        indicator = "red"
    frappe.db.commit()

    if user:
        frappe.publish_realtime(
            "msgprint",
            {"message": message, "indicator": indicator, "title": _("Content Hub Research")},
            user=user,
        )


def generate_page_title(hub, source_title, output_type):
    """Write a fresh headline for a web page or blog post, so it never reuses the source's title."""
    agent = _get_research_agent()
    messages = [
        {"role": "system", "content": PAGE_TITLE_PROMPT.format(output_type=output_type, company=_company_line())},
        {"role": "user", "content": f"Source title (do not reuse): {source_title}\n\nResearch notes:\n{(hub.research or '')[:PAGE_TITLE_RESEARCH_LIMIT]}"},
    ]
    # Reasoning models spend output tokens thinking first; a tight cap left them with no title at all.
    payload = {
        "messages": messages,
        "temperature": 0.7,
        "max_tokens": 2000,
        "reasoning": {"effort": "low", "exclude": True},
    }
    content = _openrouter_chat(agent.llm, payload, timeout=120)
    lines = (re.sub(r"^[#*\s\"'“”]+|[*\s\"'“”]+$", "", line) for line in (content or "").splitlines())
    title = next((line for line in lines if line), "")
    if not title:
        frappe.throw(_("Could not write a page title. Type one in Page Title and try again."))
    return title[:140]


def _research(hub):
    agent = _get_research_agent()
    payload = {
        "messages": _build_messages(agent, _get_brief_values(hub)),
        "plugins": [{"id": "web", "max_results": WEB_RESULTS}],
        "temperature": agent.temperature if agent.temperature is not None else 0.2,
    }
    if agent.max_tokens:
        payload["max_tokens"] = agent.max_tokens

    message = _openrouter_chat(agent.llm, payload, timeout=600, full_message=True)
    notes = (message.get("content") or "").strip()
    if not notes:
        frappe.throw(_("The Research Agent returned no research"))
    return notes + _format_sources(message.get("annotations"), notes)


def _ensure_video_transcript(hub):
    """Fetch the transcript of the hub's video, only now that research was asked for.

    Videos are screened on title and description alone. Without a transcript (no captions,
    no Transcript.io credit) research still runs on the title and description.
    """
    if hub.source_type != "YouTube Video":
        return
    video = frappe.db.get_value(
        "YouTube Video", {"content_hub": hub.name}, ["name", "video_id", "transcript"], as_dict=True
    )
    if not video or (video.transcript or "").strip():
        return

    from ai_crm.social_media.doctype.youtube_videos.youtube_workflow.services.transcript_service import (
        fetch_transcript_single_attempt,
    )

    token = frappe.get_single("YouTube Settings").get_password("transcript_io_api_token", raise_exception=False)
    result = fetch_transcript_single_attempt(video.video_id, token)
    if result.get("success") and result.get("transcript"):
        frappe.db.set_value("YouTube Video", video.name, "transcript", result["transcript"])
        frappe.db.commit()
    else:
        frappe.log_error(
            "YouTube Transcript Unavailable",
            f"Content Hub {hub.name}, video {video.video_id}: {result.get('error') or 'no transcript'}. "
            "Research used the title and description only.",
        )


def _get_research_agent():
    agent_name = frappe.db.get_single_value("Content Hub Setting", "research_agent")
    if not agent_name:
        frappe.throw(_("Set a Research Agent in Content Hub Setting first"))
    return frappe.get_doc("AI Agent", agent_name)


def _openrouter_chat(llm_name, payload, timeout, full_message=False):
    llm = frappe.get_doc("LLM", llm_name)
    if llm.provider != "OpenRouter":
        return _provider_chat(llm, payload, timeout, full_message)

    provider = frappe.get_doc("LLM Provider", llm.provider)
    api_base = (provider.api_base or OPENROUTER_API_BASE).rstrip("/")
    response = requests.post(
        f"{api_base}/chat/completions",
        headers={"Authorization": f"Bearer {provider.get_password('api_key')}"},
        json={"model": llm.name.removeprefix("openrouter/"), **payload},
        timeout=timeout,
    )
    if response.status_code != 200:
        frappe.throw(_("OpenRouter request failed ({0}): {1}").format(response.status_code, response.text[:300]))

    message = ((response.json().get("choices") or [{}])[0].get("message")) or {}
    return message if full_message else (message.get("content") or "").strip()


def _provider_chat(llm, payload, timeout, full_message=False):
    """Same call through litellm for any other LLM Provider (Anthropic, Google, OpenAI ...)."""
    import litellm
    from finbyzai.ai.generation import GenerationPolicy

    provider = frappe.get_doc("LLM Provider", llm.provider)
    params = {k: v for k, v in payload.items() if k not in ("plugins", "reasoning", "response_format")}
    if any(p.get("id") == "web" for p in payload.get("plugins") or []):
        params["web_search_options"] = {"search_context_size": "medium"}
    effort = (payload.get("reasoning") or {}).get("effort")
    if effort and "Low" in GenerationPolicy(llm.name).levels:
        params["reasoning_effort"] = effort
    if payload.get("response_format") and not llm.name.startswith("anthropic/"):
        # Anthropic builds JSON mode from a forced tool call, which Claude 5.5 models reject;
        # callers already read JSON from the text reply.
        params["response_format"] = payload["response_format"]
    params = GenerationPolicy(llm.name).resolve(params)
    try:
        response = litellm.completion(
            model=llm.name,
            api_key=(provider.get_password("api_key", raise_exception=False) or "").strip() or None,
            api_base=provider.api_base or None,
            timeout=timeout,
            **params,
        )
    except Exception as error:
        frappe.throw(_("{0} request failed: {1}").format(llm.provider, str(error)[:300]))

    message = response.choices[0].message.model_dump() if response.choices else {}
    # Anthropic web search returns citations, not OpenRouter-style annotations; map them for _format_sources.
    citations = (message.get("provider_specific_fields") or {}).get("citations") or []
    annotations = list(message.get("annotations") or [])
    for group in citations:
        for item in group if isinstance(group, list) else [group]:
            if isinstance(item, dict) and item.get("url"):
                annotations.append({"type": "url_citation", "url_citation": {"url": item["url"], "title": item.get("title")}})
    message["annotations"] = annotations
    return message if full_message else (message.get("content") or "").strip()


def _get_brief_values(hub):
    values = {
        "title": hub.title,
        "video_title": hub.title,
        "current_date": format_date(nowdate(), "d MMMM yyyy"),
        "target_audience": hub.target_audience or "Business owners, finance and operations leaders, and tech teams",
        "source_type": hub.source_type or "Manual Topic",
        "channel_name": hub.channel_name or "None",
        "channel_owner_name": "None",
        "published_date": "None",
        "video_ownership": "None",
        "description": "None",
        "transcript": "None",
    }
    if hub.source_type == "YouTube Video":
        video = frappe.db.get_value(
            "YouTube Video",
            {"content_hub": hub.name},
            ["channel_id", "channel_name", "published_on", "description", "transcript"],
            as_dict=True,
        ) or frappe._dict()
        transcript = (video.transcript or "").strip()
        values["description"] = (video.description or "").strip()[:DESCRIPTION_LIMIT] or "None"
        values["transcript"] = transcript[:TRANSCRIPT_LIMIT] or "None (not available; use the title and description)"
        values["video_ownership"] = "Our own video" if is_own_channel(video.channel_id) else "Third-party video"
        values["published_date"] = _format_published_on(video.published_on)
        values.update(_get_channel_names(video, hub))
    return values


def _get_channel_names(video, hub):
    """Every name the research notes must keep out: the handle, the channel title and the owner."""
    channel = frappe.db.get_value(
        "YouTube Channel",
        {"parent": "YouTube Settings", "channel_id": video.channel_id},
        ["channel_name", "channel_title", "channel_owner_name"],
        as_dict=True,
    ) or frappe._dict()
    names = [channel.channel_name, channel.channel_title, video.channel_name, hub.channel_name]
    unique = list(dict.fromkeys(name.strip() for name in names if (name or "").strip()))
    # The channel title is usually the presenter's own name, so it stands in until someone fills the field.
    owner = (channel.channel_owner_name or "").strip() or (channel.channel_title or "").strip()
    return {
        "channel_name": ", ".join(unique) or "None",
        "channel_owner_name": owner or "None",
    }


def _format_published_on(published_on):
    """published_on holds the API's ISO timestamp; show it as a plain date."""
    try:
        return format_date(getdate(str(published_on or "")[:10]), "d MMMM yyyy")
    except Exception:
        return "None"


def _build_messages(agent, values):
    """Render the agent's own prompt (system and human messages) with the topic's values."""
    from langchain_core.prompts import ChatPromptTemplate

    rows = [(row.type, row.content) for row in agent.messages if row.content and row.content_type in (None, "", "text")]
    if not any(role == "human" for role, _content in rows):
        rows.append(("human", DEFAULT_BRIEF))
    prompt = ChatPromptTemplate.from_messages(rows)
    messages = prompt.format_messages(**{name: values.get(name, "None") for name in prompt.input_variables})
    roles = {"system": "system", "human": "user", "ai": "assistant"}
    return [{"role": roles[m.type], "content": m.content} for m in messages]


def _format_sources(annotations, notes=""):
    # The agent's own prompt ends with a Sources section, so adding ours would duplicate it.
    if re.search(r"^#{1,6}\s*Sources\b", notes, re.MULTILINE | re.IGNORECASE):
        return ""
    sources = {}
    for item in annotations or []:
        citation = item.get("url_citation") if item.get("type") == "url_citation" else None
        if citation and citation.get("url"):
            title = re.sub(r"<[^>]*>|[\[\]]", "", citation.get("title") or "").strip()
            sources.setdefault(citation["url"], title or citation["url"])
    if not sources:
        return ""
    lines = [f"{i}. [{title}]({url})" for i, (url, title) in enumerate(sources.items(), 1)]
    return "\n\n## Sources\n" + "\n".join(lines)
