# Copyright (c) 2025, Finbyz Tech Pvt Ltd
# For license information, please see license.txt

"""
AI Service
Video relevance analysis through the Flow Agent ai_crm/youtube_analysis
"""

import frappe

from ai_crm.flow_jobs.youtube_analysis import TASK


def analyze_video(
    video_title,
    video_description,
    relevance_prompt="",
    tracker_name=None,
):
    """
    Analyze a video to determine if it's related. Waits for a Flow run, so it must be
    called from a background job.

    Args:
        video_title: Video title
        video_description: Video description from YouTube (transcripts are not fetched here)
        relevance_prompt: Relevance criteria from YouTube Settings
        tracker_name: YouTube Videos document the cost row points at

    Returns:
        dict: {
            'success': bool,
            'is_related': int (0 or 1),
            'reasoning': str
        }
    """
    try:
        input_data = {
            "title": video_title or "",
            "description": video_description or "None",
            "relevance_prompt": relevance_prompt or "",
        }

        result = TASK.run(
            input_data,
            reference_doctype="YouTube Videos" if tracker_name else None,
            reference_name=tracker_name,
        )

        return {
            'success': True,
            'is_related': int(result.is_related),
            'reasoning': str(result.reasoning)
        }

    except Exception as e:
        frappe.log_error("YouTube AI Analysis", f"Video analysis error: {str(e)}")
        return {
            'success': False,
            'is_related': 0,
            'reasoning': f"Analysis failed: {str(e)}"
        }
