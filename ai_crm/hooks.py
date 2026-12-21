app_name = "ai_crm"
app_title = "AI CRM"
app_publisher = "FinByz Tech Pvt Ltd"
app_description = "AI sales and marketing engine for ERPNext on FinByzAI: social posts, YouTube and Reddit monitoring, lead follow-ups and resume ranking"
app_email = "info@finbyz.tech"
app_license = "gpl-3.0"

# Installation
required_apps = ["erpnext", "hrms", "finbyzai"]

add_to_apps_screen = [
	{
		"name": "ai_crm",
		"logo": "/assets/ai_crm/images/ai_crm-logo.svg",
		"title": "AI CRM",
		"route": "/app/content-hub",
	}
]
# Uninstallation
# ------------

# before_uninstall = "ai_crm.uninstall.before_uninstall"
# after_uninstall = "ai_crm.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "ai_crm.utils.before_app_install"
# after_app_install = "ai_crm.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "ai_crm.utils.before_app_uninstall"
# after_app_uninstall = "ai_crm.utils.after_app_uninstall"

doctype_js = {
    "Job Opening" : "public/doctype_js/job_opening.js",
    "Job Applicant" : "public/doctype_js/job_applicant.js",
    "NextJS Page" : "public/doctype_js/nextjs_page.js",
}
# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "ai_crm.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------
doc_events = {
    "Lead": {
        "after_insert": "ai_crm.ai_crm.doctype.communication_log.communication_log.generate_followups_on_party_activity"
    },
    "Customer": {
        "after_insert": "ai_crm.ai_crm.doctype.communication_log.communication_log.generate_followups_on_party_activity"
    },
    "Job Applicant": {
        "on_update": "ai_crm.resume_ranker.api.on_update_enqueue_if_resume_added",
    },
}

scheduler_events = {
	# "all": [
	# ],
      
	"daily": [
        "ai_crm.tasks.hourly.reddit_post_generator.reset_daily_counters"
    ],
     "hourly": [
        "ai_crm.tasks.hourly.reddit_post_generator.fetch_reddit_posts",
        "ai_crm.tasks.hourly.reddit_post_generator.process_pending_ai_comments",
        "ai_crm.social_media.doctype.youtube_videos.youtube_workflow.services.background_jobs.run_youtube_workflow"
    ],
    "cron": {
        # Every 1 minute → check social media scheduled posts
        "*/10 * * * *": [
            "ai_crm.tasks.all.social_media_scheduler.schedule_social_media_posts",
            "ai_crm.scheduler_task.auto_comment_on_posts"
        ]
    }
}
# ------------------------------------------------------------------ #

# Fixtures to export
fixtures = [
   {
       "doctype": "Role",
        "filters": {"name": ["in", ["Social Media Manager"]]}
   },
    {
        "doctype": "Custom Field",
        "filters": [
            ["module", "in", ["Ai CRM", "Resume Ranker"]]
        ]
    },
    {
        "doctype": "Notification",
        "filters": {"name": ["in", ["YouTube Content Ideas Ready", "YouTube Relevant Videos Found"]]}
    },
]

# FinByzAI hub (TASK41809): tools for Flow agents, and the AI Function they use
flow_agents = ["ai_crm.flow_agents.agents"]
flow_tools = [
	"ai_crm.flow_tools.get_youtube_video_transcription",
	"ai_crm.flow_tools.generate_email_image",
]
finbyzai_prompts = ["ai_crm.flow_tools.prompts"]
finbyzai_functions = ["ai_crm.flow_tools.functions"]
