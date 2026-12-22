frappe.ui.form.on("Job Opening", {
    refresh: function (frm) {
        if (frm.is_new()) return;

        // the extraction runs in a background job and reports back with this event
        frappe.realtime.off('job_skills_extracted');
        frappe.realtime.on('job_skills_extracted', function (data) {
            if (!data || data.job_opening !== frm.doc.name) return;
            if (data.success) {
                frappe.show_alert({
                    message: __('✅ {0}', [data.message]),
                    indicator: 'green'
                }, 7);
                frm.reload_doc();
            } else {
                frappe.msgprint({
                    title: __('❌ Extraction Failed'),
                    message: data.message || __('Skill extraction failed. Check Error Log.'),
                    indicator: 'red'
                });
            }
        });

        // Add AI Skills Extraction Button
        frm.add_custom_button(__('Extract Skills with AI'), function () {
            frappe.confirm(
                __('This will extract skills from the job description using AI. Continue?'),
                function () {
                    frappe.call({
                        method: 'ai_crm.resume_ranker.api.extract_skills_from_job_opening',
                        args: {
                            job_opening_name: frm.doc.name
                        },
                        callback: function (r) {
                            if (r.message && r.message.success) {
                                frappe.show_alert({
                                    message: __('🤖 AI is analyzing the job description. The skills will appear here shortly.'),
                                    indicator: 'blue'
                                }, 10);
                            }
                        },
                        error: function () {
                            frappe.msgprint({
                                title: __('❌ Error'),
                                message: __('Could not start the skill extraction.'),
                                indicator: 'red'
                            });
                        }
                    });
                }
            );
        });
    }
});
