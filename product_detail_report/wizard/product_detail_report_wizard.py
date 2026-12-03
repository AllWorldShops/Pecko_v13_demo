# -*- coding: utf-8 -*-
import base64
import io
from collections import defaultdict
from odoo.tools import float_is_zero

from odoo import fields, models, _
from odoo.exceptions import UserError

try:
    import xlsxwriter
except ImportError:  # pragma: no cover
    xlsxwriter = None

# MO quantity as shown in the product Forecasted report:
# pending finished-product stock moves of manufacturing orders
MO_MOVE_STATES = ['waiting', 'confirmed', 'partially_available', 'assigned']

# Open PO: confirmed / locked PO with quantity not yet received
PO_OPEN_STATES = ['purchase', 'done']
# MRP PO: RFQ state
PO_RFQ_STATES = ['draft', 'sent']
# Open sale order: confirmed SO with quantity not yet delivered
SO_OPEN_STATES = ['sale']

# Custom product field that holds the manufacturer / customer (many2one to partner)
MANUFACTURER_FIELD = 'manufacturer_id'

QTY_KEYS = ('qty_available', 'mo_qty', 'po_qty', 'mrp_po_qty', 'so_qty')
NUM_KEYS = ('cost', 'vendor_price') + QTY_KEYS

# (label, key, excel column width)
COLUMNS = [
    ('Internal Reference', 'ref', 18),
    ('Name', 'name', 32),
    ('Description', 'description', 34),
    ('Manufacturer/Customer Name', 'manufacturer', 26),
    ('Base UoM', 'uom', 11),
    ('Base Cost', 'cost', 13),
    ('Cost Currency', 'cost_currency', 10),
    ('Vendor', 'vendor', 26),
    ('Vendor Price', 'vendor_price', 13),
    ('Vendor Currency', 'vendor_currency', 10),
    ('Vendor UoM', 'vendor_uom', 11),
    ('Quantity On Hand', 'qty_available', 15),
    ('Total MO QTY', 'mo_qty', 13),
    ('Open Purchase Order', 'po_qty', 15),
    ('MRP Purchase Order', 'mrp_po_qty', 15),
    ('Open Sale Order', 'so_qty', 15),
]


class ProductDetailReportWizard(models.TransientModel):
    _name = 'product.detail.report.wizard'
    _description = 'Product Details Report Wizard'

    company_id = fields.Many2one(
        'res.company', string='Company', required=True,
        default=lambda self: self.env.company)
    include_zero = fields.Boolean(
        string='Include Zero Quantity Products', default=False,
        help='If unchecked, products with Quantity On Hand equal to 0 are left out '
+             'of the report. If checked, they are included.')
    file_data = fields.Binary(string='Excel File', readonly=True)
    file_name = fields.Char(string='File Name')

    # ------------------------------------------------------------------
    # Data
    # ------------------------------------------------------------------
    def _convert_po_qty(self, qty, uom):
        """PO UoM -> MTR for length UoMs, -> pcs for other unit-type UoMs."""
        length_categ = self.env.ref('uom.uom_categ_length', raise_if_not_found=False)
        meter = self.env.ref('uom.product_uom_meter', raise_if_not_found=False)
        unit = self.env.ref('uom.product_uom_unit', raise_if_not_found=False)
        if length_categ and meter and uom.category_id == length_categ:
            return uom._compute_quantity(qty, meter, round=False)
        if unit and uom.category_id == unit.category_id:
            return uom._compute_quantity(qty, unit, round=False)
        return qty

    def _get_report_rows(self):
        self.ensure_one()
        company = self.company_id
        Product = self.env['product.product'].with_company(company)
        products = Product.search([
            ('type', '=', 'consu'),
            ('company_id', 'in', [False, company.id]),
        ], order='default_code, id')
        if not products:
            return []
        product_ids = products.ids

        # Quantity on hand: all internal locations of the company (no warehouse filter)
        on_hand = defaultdict(float)
        for product, qty in self.env['stock.quant']._read_group(
                [('product_id', 'in', product_ids),
                 ('company_id', '=', company.id),
                 ('location_id.usage', '=', 'internal')],
                groupby=['product_id'], aggregates=['quantity:sum']):
            on_hand[product.id] = qty

        if not self.include_zero:
            products = products.filtered(lambda p: not float_is_zero(on_hand.get(p.id, 0.0), precision_rounding=p.uom_id.rounding))
            if not products:
                return []
            product_ids = products.ids


        # Manufacturing orders
        mo_qty = defaultdict(float)
        for product, qty in self.env['stock.move']._read_group(
                [('product_id', 'in', product_ids),
                 ('raw_material_production_id', '!=', False),
                 ('state', 'in', MO_MOVE_STATES),
                 ('company_id', '=', company.id)],
                groupby=['product_id'], aggregates=['product_qty:sum']):
            mo_qty[product.id] = qty

        # Purchase orders: open (not received) and RFQ
        po_qty = defaultdict(float)
        mrp_po_qty = defaultdict(float)
        po_lines = self.env['purchase.order.line'].search([
            ('product_id', 'in', product_ids),
            ('order_id.state', 'in', PO_OPEN_STATES + PO_RFQ_STATES),
            ('order_id.company_id', '=', company.id),
        ])
        for line in po_lines:
            if line.order_id.state in PO_OPEN_STATES:
                remaining = line.product_qty - line.qty_received
                if remaining > 0:
                    po_qty[line.product_id.id] += self._convert_po_qty(
                        remaining, line.product_uom)
            else:
                mrp_po_qty[line.product_id.id] += self._convert_po_qty(
                    line.product_qty, line.product_uom)

        # Sale orders confirmed but not delivered
        so_qty = defaultdict(float)
        so_lines = self.env['sale.order.line'].search([
            ('product_id', 'in', product_ids),
            ('order_id.state', 'in', SO_OPEN_STATES),
            ('order_id.company_id', '=', company.id),
        ])
        for line in so_lines:
            remaining = line.product_uom_qty - line.qty_delivered
            if remaining > 0:
                so_qty[line.product_id.id] += line.product_uom._compute_quantity(
                    remaining, line.product_id.uom_id, round=False)

        rows = []
        for product in products:
            # seller = product.seller_ids.filtered(
            #     lambda s: not s.company_id or s.company_id == company)[:1]
            seller = product.product_tmpl_id.seller_ids[:1]
            vendor_uom = (seller.product_uom or product.uom_po_id) if seller else False
            row = {
                'ref': product.default_code or '',
                'name': product.name or '',
                'description': product.x_studio_field_mHzKJ or product.x_studio_field_mHzKJ or '',
                'manufacturer': product[MANUFACTURER_FIELD].name if MANUFACTURER_FIELD in product._fields and product[MANUFACTURER_FIELD] else '',
                'uom': product.uom_id.name or '',
                'cost': product.standard_price,
                'cost_currency': company.currency_id.name,
                'vendor': seller.partner_id.name if seller else '',
                'vendor_price': seller.price if seller else 0.0,
                'vendor_currency': (seller.currency_id.name or company.currency_id.name) if seller else '',
                'vendor_uom': vendor_uom.name if vendor_uom else '',
                'qty_available': on_hand.get(product.id, 0.0),
                'mo_qty': mo_qty.get(product.id, 0.0),
                'po_qty': po_qty.get(product.id, 0.0),
                'mrp_po_qty': mrp_po_qty.get(product.id, 0.0),
                'so_qty': so_qty.get(product.id, 0.0),
            }
            if not self.include_zero and float_is_zero(row['qty_available'], precision_rounding=product.uom_id.rounding):
                continue
            rows.append(row)
        return rows

    def _get_report_data(self):
        self.ensure_one()
        rows = self._get_report_rows()
        if not rows:
            raise UserError(_('No products found for the selected filters.'))
        return {
            'rows': rows,
            'company': self.company_id.id,
            'date': fields.Datetime.context_timestamp(
                self, fields.Datetime.now()).strftime('%d/%m/%Y %H:%M'),
        }

    # ------------------------------------------------------------------
    # PDF
    # ------------------------------------------------------------------
    def action_print_pdf(self):
        self.ensure_one()
        data = self._get_report_data()
        return self.env.ref(
            'product_detail_report.action_report_product_detail'
        ).report_action(self, data=data)

    # ------------------------------------------------------------------
    # Excel
    # ------------------------------------------------------------------
    def action_export_excel(self):
        self.ensure_one()
        if xlsxwriter is None:
            raise UserError(_('The python library "xlsxwriter" is required.'))
        data = self._get_report_data()
        rows = data['rows']

        output = io.BytesIO()
        wb = xlsxwriter.Workbook(output, {'in_memory': True})
        ws = wb.add_worksheet('Product Details')

        title = wb.add_format({'bold': True, 'font_size': 14})
        info = wb.add_format({'font_size': 9, 'italic': True})
        head = wb.add_format({
            'bold': True, 'font_size': 9, 'border': 1, 'bg_color': '#D9E1F2',
            'align': 'center', 'valign': 'vcenter', 'text_wrap': True})
        head_red = wb.add_format({
            'bold': True, 'font_size': 9, 'border': 1, 'bg_color': '#D9E1F2',
            'font_color': '#C00000', 'align': 'center', 'valign': 'vcenter',
            'text_wrap': True})
        text = wb.add_format({'font_size': 9, 'border': 1, 'valign': 'top', 'text_wrap': True})
        num = wb.add_format({'font_size': 9, 'border': 1, 'valign': 'top', 'num_format': '#,##0.00'})
        num_red = wb.add_format({
            'font_size': 9, 'border': 1, 'valign': 'top', 'num_format': '#,##0.00',
            'font_color': '#C00000', 'bold': True})
        total_lbl = wb.add_format({'bold': True, 'font_size': 9, 'border': 1, 'bg_color': '#F2F2F2'})
        total_num = wb.add_format({
            'bold': True, 'font_size': 9, 'border': 1, 'bg_color': '#F2F2F2',
            'num_format': '#,##0.00'})

        ws.write(0, 0, 'Product Details Report', title)
        ws.write(1, 0, '%s | %s' % (self.company_id.name, data['date']), info)

        header_row = 3
        ws.set_row(header_row, 30)
        for col, (label, key, width) in enumerate(COLUMNS):
            ws.set_column(col, col, width)
            ws.write(header_row, col, label, head_red if key == 'qty_available' else head)

        for r, row in enumerate(rows, start=header_row + 1):
            for col, (label, key, width) in enumerate(COLUMNS):
                if key in NUM_KEYS:
                    ws.write_number(r, col, row[key], num_red if key == 'qty_available' else num)
                else:
                    ws.write(r, col, row[key], text)

        last = header_row + len(rows)
        total_row = last + 1
        ws.write(total_row, 0, 'Total', total_lbl)
        for col, (label, key, width) in enumerate(COLUMNS):
            if col == 0:
                continue
            if key in QTY_KEYS:
                letter = xlsxwriter.utility.xl_col_to_name(col)
                ws.write_formula(
                    total_row, col,
                    '=SUM(%s%d:%s%d)' % (letter, header_row + 2, letter, last + 1),
                    total_num, sum(r_[key] for r_ in rows))
            else:
                ws.write(total_row, col, '', total_lbl)

        ws.autofilter(header_row, 0, last, len(COLUMNS) - 1)
        ws.freeze_panes(header_row + 1, 2)
        wb.close()

        self.write({
            'file_data': base64.b64encode(output.getvalue()),
            'file_name': 'Product_Details_Report_%s.xlsx' % fields.Date.today(),
        })
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content?model=%s&id=%s&field=file_data&filename_field=file_name&download=true' % (
                self._name, self.id),
            'target': 'self',
        }
