# -*- coding: utf-8 -*-
from odoo import api, models


class ReportProductDetail(models.AbstractModel):
    _name = 'report.product_detail_report.report_product_detail'
    _description = 'Product Details PDF Report'

    @api.model
    def _get_report_values(self, docids, data=None):
        data = data or {}
        company = self.env['res.company'].browse(data.get('company')).exists() or self.env.company
        return {
            'doc_ids': docids,
            'doc_model': 'product.detail.report.wizard',
            'company': company,
            'rows': data.get('rows', []),
            'company_name': company.name,
            'date': data.get('date', ''),
        }
