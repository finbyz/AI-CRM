import os
import re
import tempfile
import time

import frappe
from frappe import _

from finbyzai.ai.utils.knowledge_base_utils import (
    extract_csv_to_text,
    extract_docx_to_text,
    extract_excel_to_text,
    extract_pdf_to_text,
    extract_text_from_file,
)

from ai_crm.flow_jobs.resume_ranker import SKILLS_TASK, TASK

# realtime events the two form buttons wait for
ANALYZE_EVENT = "resume_ranker_done"
SKILLS_EVENT = "job_skills_extracted"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def get_verified_resume_file(applicant):
    if not applicant.resume_attachment:
        return None

    files = frappe.get_all(
        "File",
        filters={
            "attached_to_doctype": "Job Applicant",
            "attached_to_name": applicant.name,
        },
        fields=["name", "file_name"],
    )

    if not files:
        frappe.log_error(
            "Resume Ranker: no files attached to applicant",
            f"{applicant.name} points at {applicant.resume_attachment!r}, "
            "but no files are attached to it.",
        )
        return None

    if len(files) == 1:
        return files[0].name

    filename = applicant.resume_attachment.rsplit("/", 1)[-1]
    for f in files:
        if f.file_name == filename:
            return f.name

    frappe.log_error(
        "Resume Ranker: could not identify resume among attachments",
        f"{applicant.name} points at {applicant.resume_attachment!r}, "
        f"but it did not match any of: {[f.file_name for f in files]}",
    )

    return None


def _read_resume_text(file_doc):
    """Extract plain text from a resume File doc.

    Uses file_doc.get_content() so that private local files and S3/DFP
    external-storage files are both resolved correctly, then writes the
    bytes to a temporary file for the matching format extractor.
    """
    try:
        content_bytes = file_doc.get_content()
        if isinstance(content_bytes, str):
            # Frappe decodes local files that happen to be valid text (small ASCII-only PDFs);
            # re-read the raw bytes so the extractor gets the file unchanged
            with open(file_doc.get_full_path(), "rb") as f:
                content_bytes = f.read()
    except Exception as exc:
        frappe.log_error(
            "Resume Ranker: could not read resume bytes",
            f"{file_doc.name} ({file_doc.file_name}): {exc}",
        )
        return None

    name_suffix = os.path.splitext(file_doc.file_name)[-1].lower()
    suffix = _detect_suffix(content_bytes, name_suffix) or name_suffix or ".pdf"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(content_bytes)
            tmp_path = tmp.name
        success, content, error = _extract_text_from_local_file(tmp_path, suffix)
        result = {"success": success, "content": content, "error": error}
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)

    if not result.get("success"):
        frappe.log_error(
            "Resume Ranker: could not extract text from resume",
            f"{file_doc.name} ({file_doc.file_name}): {result.get('error')}",
        )
        _note_unreadable_resume(file_doc, result.get("error"))
        return None

    return result.get("content")


def _detect_suffix(content_bytes, name_suffix=""):
    """Return the real file type from the first bytes, so a misnamed file
    (a PDF saved as .docx, a .doc renamed .docx) still goes to the right extractor."""
    head = (content_bytes or b"")[:8]
    if head.startswith(b"%PDF"):
        return ".pdf"
    if head.startswith(b"PK"):
        return name_suffix if name_suffix == ".xlsx" else ".docx"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return ".doc"
    return None


def _extract_doc_to_text(file_path):
    """Old Word .doc: use antiword or catdoc when the server has one installed."""
    import shutil
    import subprocess

    for tool in ("antiword", "catdoc"):
        if shutil.which(tool):
            try:
                out = subprocess.run(
                    [tool, file_path], capture_output=True, timeout=60, check=True
                ).stdout.decode("utf-8", "ignore").strip()
            except Exception as exc:
                return False, None, f"{tool} failed: {exc}"
            if out:
                return True, out, None
            return False, None, "No text found in .doc file"
    return False, None, "Unsupported file type: .doc (install antiword on the server to read it)"


def _note_unreadable_resume(file_doc, error):
    """Tell HR on the applicant that this resume needs a manual look."""
    if file_doc.attached_to_doctype != "Job Applicant" or not file_doc.attached_to_name:
        return
    error = frappe.utils.cstr(error)
    if "No extractable text" in error:
        reason = _("it looks like a scanned image with no text layer")
    elif "file type: .doc" in error or "in .doc file" in error:
        reason = _("it is an old Word .doc file")
    else:
        reason = _("the file could not be opened")
    try:
        frappe.get_doc("Job Applicant", file_doc.attached_to_name).add_comment(
            "Comment",
            _("AI Resume Ranker could not read the resume {0} because {1}. "
              "Please review it manually, or ask the candidate for a text PDF or .docx.").format(
                file_doc.file_name, reason
            ),
        )
    except Exception:
        frappe.log_error("Resume Ranker: could not add unreadable-resume comment")


def _extract_text_from_local_file(file_path, suffix):
    extractors = {
        ".doc": _extract_doc_to_text,
        ".csv": extract_csv_to_text,
        ".docx": extract_docx_to_text,
        ".pdf": extract_pdf_to_text,
        ".txt": extract_text_from_file,
        ".xls": extract_excel_to_text,
        ".xlsx": extract_excel_to_text,
    }
    extractor = extractors.get(suffix.lower())
    if not extractor:
        return False, None, f"Unsupported file type: {suffix.lower()}"

    return extractor(file_path)


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def exponential_weighted_score(skill_scores, required_skills_order, decay: float = 0.95):
    """Weighted average over every required skill.

    The requirement list is the denominator, so an unanswered or hallucinated
    skill counts as zero. Duplicates keep the first response. Scores are clamped
    to [0, 100]. decay=0.95 gives each subsequent required skill ~5 % less
    weight, prioritising the most important skills at the top of the list.
    """
    by_skill: dict[str, float] = {}
    for item in skill_scores or []:
        name = getattr(item, "skill_name", None)
        score = getattr(item, "score", None)
        if name is None or score is None:
            continue
        key = name.strip().lower()
        if key in by_skill:
            continue  # first response wins; duplicates cannot inflate score
        try:
            score = float(score)
        except (TypeError, ValueError):
            continue
        by_skill[key] = min(max(score, 0.0), 100.0)

    total_score = total_weight = 0.0
    for position, skill_name in enumerate(required_skills_order):
        weight = decay ** position
        total_score += by_skill.get(skill_name.strip().lower(), 0.0) * weight
        total_weight += weight

    return (total_score / total_weight) if total_weight else 0.0



def set_ai_summary(applicant, result):
    """Map all summary fields from the agent result onto the applicant doc."""
    applicant.ai_feedback            = getattr(result, "feedback", None)
    applicant.ai_overall_score       = getattr(result, "overall_score", None)
    applicant.skill_match_percentage = getattr(result, "skill_match_percentage", None)
    applicant.matched_skills_count   = getattr(result, "matched_skills_count", None)
    applicant.total_required_skills  = getattr(result, "total_required_skills", None)
    # ERPNext experience is distinct from generic ERP (SAP ≠ ERPNext hire)
    applicant.erpnext_experiance = 1 if getattr(result, "has_erpnext_experience", False) else 0
    applicant.erp_experiance     = 1 if getattr(result, "has_erp_experience", False) else 0


# ---------------------------------------------------------------------------
# Core ranking
# ---------------------------------------------------------------------------

def _rank_applicant(applicant_name):
    applicant = frappe.get_doc("Job Applicant", applicant_name)

    if not applicant.job_title:
        frappe.log_error(
            "Resume Ranker: no job opening",
            f"Job Applicant {applicant_name} has no job_title.",
        )
        return

    resume_file_name = get_verified_resume_file(applicant)
    if not resume_file_name:
        return

    job_opening = frappe.get_doc("Job Opening", applicant.job_title)
    skills = [row.skill for row in job_opening.required_skills]

    if not skills and (job_opening.description or job_opening.small_description or job_opening.skills):
        # extract the opening's skills once, instead of failing every applicant until someone does
        try:
            _extract_and_save_skills(job_opening)
        except Exception:
            frappe.log_error("Resume Ranker: automatic skill extraction failed", job_opening.name)
        job_opening.reload()
        skills = [row.skill for row in job_opening.required_skills]

    if not skills:
        frappe.log_error(
            "Resume Ranker: no required skills",
            f"Job Opening {job_opening.name} has no required_skills. "
            "Run skill extraction on the opening before ranking applicants.",
        )
        return

    resume_text = _read_resume_text(frappe.get_doc("File", resume_file_name))
    if not resume_text:
        return

    # a Flow run that waits: this function runs in a background job only
    result = TASK.run(
        {"resume_text": resume_text, "skills": ",".join(skills)},
        reference_doctype="Job Applicant",
        reference_name=applicant.name,
    )

    if not result:
        frappe.log_error(
            "Resume Ranker: empty AI response",
            f"Job Applicant {applicant_name} — agent returned no result.",
        )
        return

    score = exponential_weighted_score(result.skill_scores, skills)
    _save_ranking(applicant, result, score)
    return True


def _fit_data(value, limit=140):
    """Skill Score skill/reason are Data fields (140 chars); AI text can be longer."""
    value = frappe.utils.cstr(value).strip()
    return value if len(value) <= limit else value[: limit - 3].rstrip() + "..."


def _apply_ranking(applicant, result, score):
    set_ai_summary(applicant, result)

    applicant.skill_score = []
    for skill in result.skill_scores or []:
        applicant.append("skill_score", {
            "skill":  _fit_data(skill.skill_name),
            "score":  skill.score,
            "reason": _fit_data(skill.reason),
        })

    applicant.score = score


def _save_ranking(applicant, result, score, attempts=3):
    """Save the ranking, reloading and retrying if the applicant changed meanwhile.

    The website attaches the resume to the same Job Applicant while this job runs,
    so the save can hit "Record has changed since last read" or a modified-timestamp
    conflict. The AI result is kept and re-applied; the agent is not called again.
    """
    for attempt in range(attempts):
        _apply_ranking(applicant, result, score)
        try:
            applicant.save(ignore_permissions=True)
            return
        except (frappe.QueryDeadlockError, frappe.TimestampMismatchError):
            if attempt == attempts - 1:
                raise
            frappe.db.rollback()
            time.sleep(2 * (attempt + 1))
            applicant = frappe.get_doc("Job Applicant", applicant.name)


def process_applicant_background(applicant_name):
    """Background-worker entry point. Elevates to Administrator for the run.
    Returns True when a ranking was saved."""
    original_user = frappe.session.user
    frappe.set_user("Administrator")
    try:
        return _rank_applicant(applicant_name)
    finally:
        frappe.set_user(original_user)


def analyze_candidate_job(applicant_name, notify_user):
    """Job behind the Analyze button: rank, then tell the user who asked."""
    ranked = False
    try:
        ranked = bool(process_applicant_background(applicant_name))
        frappe.db.commit()  # the form reloads on the event, so the ranking must be saved first
    except Exception:
        frappe.db.rollback()
        frappe.log_error(f"Resume Ranker: analysis failed for {applicant_name}")
    frappe.publish_realtime(
        ANALYZE_EVENT, {"applicant": applicant_name, "success": ranked}, user=notify_user
    )


def extract_skills_job(job_opening_name, notify_user):
    """Job behind the Extract Skills button. Runs as the user who asked, as the save did before."""
    try:
        skills = _extract_and_save_skills(frappe.get_doc("Job Opening", job_opening_name))
        frappe.db.commit()
        result = {"success": True, "message": f"Successfully extracted {len(skills)} skills", "skills": skills}
    except Exception:
        frappe.db.rollback()
        frappe.log_error(f"Resume Ranker: skill extraction failed for {job_opening_name}")
        result = {"success": False, "message": _("Skill extraction failed. Check Error Log.")}
    result["job_opening"] = job_opening_name
    frappe.publish_realtime(SKILLS_EVENT, result, user=notify_user)


def _enqueue_ranking(applicant_name):
    frappe.enqueue(
        "ai_crm.resume_ranker.api.process_applicant_background",
        queue="long",
        timeout=1200,
        applicant_name=applicant_name,
        enqueue_after_commit=True,
    )


# ---------------------------------------------------------------------------
# Document hooks
# ---------------------------------------------------------------------------

def on_update_enqueue_if_resume_added(doc, method=None):
    """Enqueue ranking when a resume is first added to a Job Applicant."""
    if not doc.resume_attachment or not doc.job_title:
        return

    before = doc.get_doc_before_save()
    if before and before.resume_attachment:
        return

    _enqueue_ranking(doc.name)


# ---------------------------------------------------------------------------
# Whitelisted API
# ---------------------------------------------------------------------------

@frappe.whitelist(methods=["POST"])
def extract_skills_from_job_opening(job_opening_name: str):
    """Queue skill extraction for a Job Opening. The result comes as realtime event SKILLS_EVENT."""
    frappe.has_permission("Job Opening", "write", doc=job_opening_name, throw=True)

    frappe.enqueue(
        "ai_crm.resume_ranker.api.extract_skills_job",
        queue="long",
        timeout=1200,
        job_id=f"job_skills_extractor::{job_opening_name}",
        deduplicate=True,
        job_opening_name=job_opening_name,
        notify_user=frappe.session.user,
    )
    return {"success": True, "queued": True}


def _extract_and_save_skills(job_opening):
    """Fill the opening's required_skills from its description. Background jobs only (a Flow run that waits)."""
    result = SKILLS_TASK.run(
        {
            "designation": job_opening.designation or "",
            "small_description": job_opening.small_description or "",
            "description": job_opening.description or "",
            "skills": job_opening.skills or "",
        },
        reference_doctype="Job Opening",
        reference_name=job_opening.name,
    )

    required_skills = result.skills
    job_opening.required_skills = []
    for skill in required_skills:
        job_opening.append("required_skills", {"skill": skill})
    job_opening.save()
    return required_skills


@frappe.whitelist(methods=["POST"])
def analyze_candidate(applicant_name: str, job_title: str = None):
    """Queue resume ranking for a Job Applicant. The result comes as realtime event ANALYZE_EVENT.

    job_title is accepted but intentionally ignored — the opening is always
    derived from the applicant to prevent scoring against a different (easier)
    set of requirements.
    """
    frappe.has_permission("Job Applicant", "write", doc=applicant_name, throw=True)
    frappe.enqueue(
        "ai_crm.resume_ranker.api.analyze_candidate_job",
        queue="long",
        timeout=1200,
        job_id=f"resume_ranker::{applicant_name}",
        deduplicate=True,
        applicant_name=applicant_name,
        notify_user=frappe.session.user,
    )
    return {"success": True, "queued": True}
