import frappe
from frappe.model.document import Document

from ai_crm.social_media.doctype.content_hub.generation import create_nextjs_page, queue_posts, queue_posts_for_idea
from ai_crm.social_media.doctype.content_hub.research import queue_research, start_research_for_video
from ai_crm.utils.permissions import require_permission


class ContentHub(Document):

    @frappe.whitelist(methods=["POST"])
    def start_research(self):
        self.check_permission("write")
        queue_research(self)
        return {"research_status": "Queued"}

    @frappe.whitelist(methods=["POST"])
    def generate_social_posts(self, targets: str | list, instruction: str | None = None):
        self.check_permission("write")
        return queue_posts(self, targets, instruction=instruction)

    @frappe.whitelist(methods=["POST"])
    def create_web_page(self, output_type: str):
        self.check_permission("read")
        return create_nextjs_page(self, output_type)


@frappe.whitelist(methods=["POST"])
def start_video_research(video_row: str):
    require_permission("Content Hub", "write")
    return start_research_for_video(video_row)
