# Copyright (c) 2025, Finbyz Tech Pvt Ltd
# For license information, please see license.txt

"""
Clear video descriptions that were stored in the transcript field.

New video rows used to be created with the YouTube description already in
`transcript`. Every later step reads a non-empty transcript as "captions are
already here": the transcript queue only looks for rows with an empty
transcript, so those videos were never fetched, and the relevance agent judged
them on a line or two of marketing copy.

The fetcher no longer seeds the field. This clears the rows it already wrote so
the queue picks them up, and is limited to short transcripts that produced no
usable analysis, which is the shape a description leaves behind. A real caption
track for one of these videos comes back on the next queue run.
"""

import frappe

# Descriptions are a line or two; a caption track worth researching is far longer.
DESCRIPTION_MAX_CHARS = 2000


def execute():
    frappe.db.sql(
        """
        update `tabYouTube Video`
        set transcript = '',
            last_analyzed_on = null,
            analysis_reasoning = 'Transcript queued for retry'
        where ifnull(transcript, '') != ''
          and char_length(transcript) < %s
          and (
              ifnull(analysis_reasoning, '') = ''
              or analysis_reasoning like 'Analysis failed%%'
              or last_analyzed_on is null
          )
        """,
        DESCRIPTION_MAX_CHARS,
    )
    frappe.db.commit()
