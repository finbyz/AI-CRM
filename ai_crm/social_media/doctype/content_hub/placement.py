"""Place a new NextJS Page in the site: route, parent, breadcrumb, schema type, menu, links.

The Page Placement Agent decides from the live pages closest to the topic (website chatbot knowledge base,
kept in step with the sitemap), the site's sections and the header menu (in the agent's system prompt).
"""

import collections
import json
import re

import frappe
from frappe import _

PLACEMENT_AGENT = "Page Placement Agent"
SUMMARY_CHARS = 1500
NEAR_PAGES = 8
RELATED_MAX = 6
RELATED_MIN_SCORE = 0.70
SCHEMA_TYPES = {
    "WebPage", "Service", "ProfessionalService", "SoftwareApplication", "Product", "TechArticle", "HowTo", "BlogPosting",
}
# Kept on the same page, never replaced by the agent's choice.
INTERNAL_SCHEMA_TYPES = {"FAQPage", "BreadcrumbList", "Organization", "WebSite", "Corporation"}


def plan_page_placement(page_name):
    page = frappe.get_doc("NextJS Page", page_name)
    page.check_permission("write")
    if not frappe.db.exists("AI Agent", PLACEMENT_AGENT):
        frappe.throw(_("AI Agent {0} is missing").format(PLACEMENT_AGENT))

    live = _live_paths()
    pages = [
        p for p in frappe.get_all(
            "NextJS Page", filters={"is_published": 1}, fields=["name", "route", "title", "is_group"]
        )
        if p.route and p.route in live and p.name != page.name
    ]
    by_route = {p.route: p for p in pages}
    near = _closest_pages(page, live)
    plan = _ask_agent(page, _sections_text(pages), _near_text(near, by_route))

    route = _clean_route(plan.get("route"))
    if not route:
        return {"success": False, "message": _("The agent gave no usable route; the page stays at {0}").format(page.route)}
    folder = route.rsplit("/", 1)[0]
    if folder not in live and not any(p.route.startswith(folder + "/") for p in pages):
        return {"success": False, "message": _("Suggested section {0} does not exist; the page stays at {1}").format(folder, page.route)}
    taken = frappe.db.get_value("NextJS Page", {"route": route, "name": ("!=", page.name)}, "name")
    if taken:
        return {"success": False, "message": _("{0} is already used by {1}; the page stays at {2}").format(route, taken, page.route)}

    page.route = route
    page.actual_route = route
    parent = frappe.db.get_value("NextJS Page", {"route": folder, "is_group": 1}, "name")
    if parent:
        page.parent_nextjs_page = parent
    menu = plan.get("menu") or {}
    if plan.get("navigation_title"):
        page.navigation_title = str(plan["navigation_title"])[:140]
    # Menu and parent-page listing are automatic on finbyz.tech (nav-pages + "In this section", 15 Nov 2026), so the
    # agent no longer hides pages; its menu choice is only a suggestion in the Comment.

    schema_type = plan.get("schema_type")
    if schema_type in SCHEMA_TYPES and frappe.db.exists("NextJS Schema Type", schema_type):
        row = next((r for r in page.nextjs_page_schema if r.schema_type not in INTERNAL_SCHEMA_TYPES), None)
        if row and not row.schema_json:
            row.schema_type = schema_type
        elif not row:
            page.append("nextjs_page_schema", {"schema_type": schema_type})

    related = []
    for r in plan.get("related") or []:
        p = by_route.get(_norm(r))
        if p and near.get(p.route, 0) >= RELATED_MIN_SCORE and p not in related:
            related.append(p)
    related = related[:RELATED_MAX]
    if not related:
        # Keep earlier picks, but never links to pages that are not live.
        related = [by_route[r.route] for r in page.nextjs_related_page if r.route in by_route][:RELATED_MAX]
    if related or page.nextjs_related_page:
        images = dict(frappe.get_all("NextJS Page", filters={"name": ("in", [p.name for p in related])}, fields=["name", "image"], as_list=True))
        page.set("nextjs_related_page", [
            {"page": p.name, "title": p.title, "route": p.route, "image": images.get(p.name)} for p in related
        ])

    page.save()
    page.add_comment("Comment", _placement_note(plan, route, menu, related, live))

    message = _("Placed at {0}").format(route)
    if related:
        message += _("; {0} related pages").format(len(related))
    if menu.get("add") and menu.get("path"):
        message += _("; menu: {0} > {1}").format(menu["path"], menu.get("label") or page.navigation_title)
    if plan.get("verdict") in ("covered", "competing"):
        message += _(". Warning: {0}").format(plan.get("overlap_note") or plan["verdict"])
    return {"success": True, "message": message}


def _live_paths():
    from finbyzweb.finbyzweb import kb_sync

    try:
        return set(kb_sync.sitemap_paths())
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Page placement: sitemap unavailable")
        return set(frappe.get_all("NextJS Page", filters={"is_published": 1}, pluck="route"))


def _closest_pages(page, live):
    """{route: best similarity} of live pages near the page's topic, from the website knowledge base."""
    from finbyzweb.finbyzweb import kb_sync

    summary = _summary(page)
    queries = [page.title, f"{page.title}. {summary[:300]}"]
    near = {}
    try:
        for found in kb_sync.overlap(queries, k=40, top=NEAR_PAGES).values():
            for e in found:
                if e["page"] in live and e["page"] != page.route:
                    near[e["page"]] = max(near.get(e["page"], 0), e["score"])
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Page placement: knowledge base search failed")
    return near


def _summary(page):
    body = page.content_md or frappe.utils.strip_html_tags(page.content or "")
    return body.split("## Key Facts")[0][:SUMMARY_CHARS].strip()


def _sections_text(pages):
    sections = collections.defaultdict(list)
    for p in pages:
        parts = p.route.strip("/").split("/")
        if len(parts) >= 2:
            sections["/" + "/".join(parts[:2])].append(p)
    index = {p.route for p in pages}
    return "\n".join(
        f"{route} ({len(items)} pages{', index page exists' if route in index else ''}) e.g. "
        + "; ".join(p.title for p in items[:3])
        for route, items in sorted(sections.items(), key=lambda kv: -len(kv[1]))
    )


def _near_text(near, by_route):
    return "\n".join(
        f"{score:.3f} {route} - {(by_route.get(route) or {}).get('title') or ''}"
        for route, score in sorted(near.items(), key=lambda kv: -kv[1])
    ) or "(none found)"


def _ask_agent(page, sections, near):
    from ai_crm.social_media.doctype.content_hub.generation import _strip_code_fence
    from ai_crm.social_media.doctype.content_hub.research import _openrouter_chat

    agent = frappe.get_doc("AI Agent", PLACEMENT_AGENT)
    system = "\n\n".join(m.content for m in agent.messages if m.type == "system" and m.content)
    user = (
        f"NEW PAGE\nTitle: {page.title}\nType: {page.page_type}\nCurrent route: {page.route}\n"
        f"Summary:\n{_summary(page)}\n\nSECTIONS\n{sections}\n\nCLOSEST LIVE PAGES (knowledge base)\n{near}"
    )
    payload = {
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_object"},
        "max_tokens": agent.max_tokens or 3000,
    }
    if agent.temperature is not None:
        payload["temperature"] = agent.temperature
    content = _openrouter_chat(agent.llm, payload, timeout=180)
    try:
        plan = json.loads(_strip_code_fence(content))
    except ValueError:
        frappe.throw(_("The Page Placement Agent did not return JSON"))
    return plan if isinstance(plan, dict) else {}


def _norm(route):
    return "/" + str(route or "").strip().strip("/")


def _clean_route(route):
    """'/a/b/c' in lowercase slug parts, at least two levels deep; None if unusable."""
    from finbyzweb.nextjs_web.doctype.nextjs_page.nextjs_page import slugify

    parts = [slugify(part) for part in str(route or "").split("/")]
    parts = [p for p in parts if p]
    return "/" + "/".join(parts) if len(parts) >= 2 else None


def _placement_note(plan, route, menu, related, live):
    esc = frappe.utils.escape_html
    lines = [f"<b>Page placement</b> ({esc(plan.get('verdict') or 'new')}): {esc(route)}"]
    if plan.get("overlap_note"):
        lines.append(f"Overlap: {esc(plan['overlap_note'])}")
    crumbs = " &gt; ".join(esc(str(c.get("name") or "")) for c in plan.get("breadcrumb") or [] if isinstance(c, dict))
    if crumbs:
        lines.append(f"Breadcrumb: {crumbs}")
    lines.append(f"Schema: {esc(str(plan.get('schema_type') or ''))}")
    if menu.get("add"):
        lines.append(f"Header menu: add under <b>{esc(str(menu.get('path') or ''))}</b> as \"{esc(str(menu.get('label') or ''))}\" ({esc(str(menu.get('reason') or ''))})")
    else:
        lines.append(f"Header menu: not added ({esc(str(menu.get('reason') or ''))})")
    links = [l for l in plan.get("link_from") or [] if isinstance(l, dict) and _norm(l.get("route")) in live]
    if links:
        lines.append("Add a link to this page from:<ul>" + "".join(
            f"<li>{esc(l['route'])} - anchor \"{esc(str(l.get('anchor') or ''))}\"</li>" for l in links
        ) + "</ul>")
    if related:
        lines.append("Related pages: " + ", ".join(esc(p.route) for p in related))
    if plan.get("reason"):
        lines.append(f"Why: {esc(plan['reason'])}")
    return "<br>".join(lines)
