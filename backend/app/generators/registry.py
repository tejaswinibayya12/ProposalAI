"""Maps deliverable id -> independently callable generator."""
from . import (rfp_report_generator, mapping_report_generator, gap_report_generator, architecture_generator,
               wbs_excel_generator, resource_excel_generator, timeline_generator, cost_excel_generator,
               proposal_ppt_generator, executive_summary_generator, risk_report_generator, validation_report_generator,
               rfp_response_generator)

GENERATORS = {
    "rfp_report": rfp_report_generator.generate, "mapping_report": mapping_report_generator.generate,
    "gap_report": gap_report_generator.generate, "architecture": architecture_generator.generate,
    "wbs": wbs_excel_generator.generate, "resources": resource_excel_generator.generate,
    "timeline": timeline_generator.generate, "cost": cost_excel_generator.generate,
    "proposal_ppt": proposal_ppt_generator.generate, "exec_summary": executive_summary_generator.generate,
    "rfp_responses": rfp_response_generator.generate, "risk_report": risk_report_generator.generate, "validation_report": validation_report_generator.generate,
}
