frappe.ui.form.on("Job Applicant", {
    refresh(frm) {
        if (frm.is_new()) return;

        // the analysis runs in a background job and reports back with this event
        frappe.realtime.off('resume_ranker_done');
        frappe.realtime.on('resume_ranker_done', (data) => {
            if (!data || data.applicant !== frm.doc.name) return;
            if (data.success) {
                frappe.show_alert({
                    message: __('✅ Analysis completed successfully'),
                    indicator: 'green'
                }, 10);
                frm.reload_doc();
            } else {
                frappe.msgprint({
                    title: __('❌ Analysis Failed'),
                    message: __('The resume could not be analyzed. Check the comments on this applicant and the Error Log.'),
                    indicator: 'red'
                });
            }
        });

        frm.add_custom_button(__('Analyze'), () => {
            frappe.confirm(
                __('This will analyze applicant resume and provide score for each skill. Continue?'),
                () => {
                    frappe.call({
                        method: 'ai_crm.resume_ranker.api.analyze_candidate',
                        args: {
                            applicant_name: frm.doc.name,
                            job_title: frm.doc.job_title
                        },

                        callback(r) {
                            if (r.message?.success) {
                                frappe.show_alert({
                                    message: __('🔍 Analysis started. The scores will appear here in about a minute.'),
                                    indicator: 'blue'
                                }, 10);
                            }
                        },

                        error() {
                            frappe.msgprint({
                                title: __('❌ Error'),
                                message: __('Could not start the analysis.'),
                                indicator: 'red'
                            });
                        }
                    });
                }
            );
        });
    }
});
