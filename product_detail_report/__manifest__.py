# -*- coding: utf-8 -*-
{
    'name': 'Product Details Report (Excel & PDF)',
    'version': '18.0.1.0.0',
    'category': 'Inventory/Reporting',
    'summary': 'Product stock, MO, PO, MRP plan PO and open sale order quantities in one Excel / PDF report',
    'description': """
Product Details Report
======================
One report per product showing:

* Stock on hand together with the base price (cost)
* Total Manufacturing Order quantity (plan + release)
* Open Purchase Order quantity (in the PO UoM, converted to MTR / pcs)
* MRP plan Purchase Order quantity (in the PO UoM, converted to MTR / pcs)
* Open Sale Order quantity

Print as PDF (landscape) or download as Excel from a single wizard
(Inventory > Reporting > Product Details Report).
    """,
    'author': 'Custom',
    'license': 'LGPL-3',
    'depends': ['stock', 'mrp', 'purchase', 'sale'],
    'data': [
        'security/ir.model.access.csv',
        'report/product_detail_report_templates.xml',
        'wizard/product_detail_report_wizard_views.xml',
    ],
    'installable': True,
    'application': False,
}
