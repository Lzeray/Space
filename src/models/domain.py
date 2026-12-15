"""Domain operators shared by the synthetic package builder and the compact compiler.

The functions construct typed ASTs only. No database access or model transport.
"""
def rel(sid: str, name: str) -> dict:
    return {"id": sid, "op": "relation", "name": name}


def filt(sid: str, src: str, where: list | dict) -> dict:
    return {"id": sid, "op": "filter", "from": src, "where": where}


def agg(sid: str, src: str, group_by: list[str], aggs: list[dict]) -> dict:
    return {"id": sid, "op": "aggregate", "from": src, "group_by": group_by, "aggs": aggs}


def mp(sid: str, src: str, assign: dict) -> dict:
    return {"id": sid, "op": "map", "from": src, "assign": assign}


def sel(sid: str, src: str, fields: dict) -> dict:
    return {"id": sid, "op": "select", "from": src, "fields": fields}


def join(sid: str, left: str, right: str, how: str, on: list, fields: dict) -> dict:
    return {"id": sid, "op": "join", "left": left, "right": right, "how": how,
            "on": on, "fields": fields}


def anti(sid: str, left: str, right: str, on: list) -> dict:
    return {"id": sid, "op": "anti_join", "left": left, "right": right, "on": on}


def sort(sid: str, src: str, by: list[dict], limit) -> dict:
    return {"id": sid, "op": "sort", "from": src, "by": by, "limit": limit}


def srt(field: str, direction: str = "asc") -> dict:
    return {"field": field, "dir": direction}


def distinct(sid: str, src: str) -> dict:
    return {"id": sid, "op": "distinct", "from": src}


def scalar(name, slots, steps, field, template, description=""):
    p = {"name": name, "slots": slots, "steps": steps,
         "output": {"shape": "scalar", "from": steps[-1]["id"], "field": field, "template": template}}
    if description:
        p["description"] = description
    return p


def records(name, slots, steps, fields, row_template, description="", empty_template=None):
    out = {"shape": "records", "from": steps[-1]["id"], "fields": fields, "row_template": row_template}
    if empty_template:
        out["empty_template"] = empty_template
    p = {"name": name, "slots": slots, "steps": steps, "output": out}
    if description:
        p["description"] = description
    return p


def obj(name, slots, steps, fields, template, description=""):
    p = {"name": name, "slots": slots, "steps": steps,
         "output": {"shape": "object", "from": steps[-1]["id"], "fields": fields, "template": template}}
    if description:
        p["description"] = description
    return p


def salary_program(name: str, slots: list[str], include_ndfl: bool, employee_filter: bool) -> dict:
    where = [
        {"field": "org_id", "op": "in_slot", "slot": "org"},
        {"field": "period", "op": "in_period", "slot": "period"},
    ]
    if employee_filter:
        where.insert(0, {"field": "employee_id", "op": "in_slot", "slot": "employee"})
    aggs = [
        {"as": "accrued", "fn": "sum", "field": "accrued"},
        {"as": "payout", "fn": "sum", "field": "payout"},
    ]
    if include_ndfl:
        aggs.insert(1, {"as": "ndfl", "fn": "sum", "field": "ndfl"})
    assign = {
        "accrued": {"coalesce": [{"ref": "accrued"}, {"const": 0}]},
        "payout": {"coalesce": [{"ref": "payout"}, {"const": 0}]},
    }
    if include_ndfl:
        assign["ndfl"] = {"coalesce": [{"ref": "ndfl"}, {"const": 0}]}
    fields = {"начислено": "accrued"}
    if include_ndfl:
        fields["ндфл"] = "ndfl"
    fields["на_руки"] = "payout"
    tpl = "Начислено {начислено:money} руб."
    if include_ndfl:
        tpl += ", НДФЛ {ндфл:money} руб."
    tpl += ", выдано на руки {на_руки:money} руб."
    steps = [rel("p", "payroll"), filt("f", "p", where),
             agg("a", "f", [], aggs), mp("m", "a", assign)]
    return obj(name, slots, steps, fields, tpl,
               "Payroll sums by employee and/or organization for a period.")


def profit_over_cost():
    P = {}
    markup_steps = [
        rel("l", "sale_lines"),
        filt("f", "l", [
            {"field": "org_id", "op": "in_slot", "slot": "org"},
            {"field": "date", "op": "in_period", "slot": "period"},
        ]),
        agg("a", "f", [], [
            {"as": "revenue", "fn": "sum", "field": "line_amount"},
            {"as": "cost", "fn": "sum", "field": "cost"},
        ]),
        mp("m1", "a", {
            "revenue": {"coalesce": [{"ref": "revenue"}, {"const": 0}]},
            "cost": {"coalesce": [{"ref": "cost"}, {"const": 0}]},
        }),
        mp("m2", "m1", {"profit": {"sub": [{"ref": "revenue"}, {"ref": "cost"}]}}),
        mp("m3", "m2", {"ratio": {"mul": [
            {"div": [{"ref": "profit"}, {"ref": "cost"}]}, {"const": 100}]}}),
        mp("m4", "m3", {"markup": {"round": [{"ref": "ratio"}, 2]}}),
    ]
    P["markup_percent"] = scalar(
        "markup_percent", ["org", "period"], markup_steps, "markup",
        "Наценка к себестоимости составляет {markup:percent}%.",
        "Markup to cost: profit divided by cost times one hundred.",
    )

    return P

def profit_over_revenue():
    P = {}
    margin_steps = [
        rel("l", "sale_lines"),
        filt("f", "l", [
            {"field": "org_id", "op": "in_slot", "slot": "org"},
            {"field": "date", "op": "in_period", "slot": "period"},
        ]),
        agg("a", "f", [], [
            {"as": "revenue", "fn": "sum", "field": "line_amount"},
            {"as": "cost", "fn": "sum", "field": "cost"},
        ]),
        mp("m1", "a", {
            "revenue": {"coalesce": [{"ref": "revenue"}, {"const": 0}]},
            "cost": {"coalesce": [{"ref": "cost"}, {"const": 0}]},
        }),
        mp("m2", "m1", {"profit": {"sub": [{"ref": "revenue"}, {"ref": "cost"}]}}),
        mp("m3", "m2", {"ratio": {"mul": [
            {"div": [{"ref": "profit"}, {"ref": "revenue"}]}, {"const": 100}]}}),
        mp("m4", "m3", {"margin": {"round": [{"ref": "ratio"}, 2]}}),
    ]
    P["margin_percent"] = scalar(
        "margin_percent", ["org", "period"], margin_steps, "margin",
        "Маржинальность к выручке составляет {margin:percent}%.",
        "Margin to revenue: profit divided by revenue times one hundred.",
    )


    return P

def positive_stock():
    P = {}
    P["stock_balance_list"] = records(
        "stock_balance_list", ["product", "warehouse", "as_of", "limit"],
        [rel("sm", "stock_moves"),
         filt("f", "sm", [
             {"field": "nomenclature_id", "op": "in_slot", "slot": "product"},
             {"field": "warehouse_id", "op": "in_slot", "slot": "warehouse"},
             {"field": "period", "op": "before_period_end", "slot": "as_of"},
         ]),
         agg("a", "f", ["nomenclature_name", "warehouse_name", "unit"], [
             {"as": "balance", "fn": "sum", "field": "movement_qty"}]),
         filt("pos", "a", [{"field": "balance", "op": "gt", "value": 0}]),
         sort("srt", "pos", [srt("nomenclature_name"), srt("warehouse_name")], {"slot": "limit"})],
        {"товар": "nomenclature_name", "склад": "warehouse_name",
         "остаток": "balance", "единица": "unit"},
        "{товар} — {склад}: {остаток} {единица}",
        "Positive stock balances by product and warehouse at as-of date.",
    )


    return P

def inventory_demand():
    P = {}
    # Shortage and purchases share demand/stock branches.
    shortage_base = [
        rel("ol", "order_lines"),
        filt("fo", "ol", [
            {"field": "posted", "op": "eq", "value": 1},
            {"field": "deleted", "op": "eq", "value": 0},
            {"field": "status", "op": "in", "value": ["В работе", "Ожидает оплаты"]},
            {"field": "warehouse_id", "op": "in_slot", "slot": "warehouse"},
        ]),
        rel("sales", "sales"),
        anti("open", "fo", "sales", [["order_id", "order_id"]]),
        agg("demand", "open", ["nomenclature_id", "nomenclature_name", "warehouse_id", "warehouse_name"], [
            {"as": "demand_qty", "fn": "sum", "field": "qty"}]),
        rel("sm", "stock_moves"),
        filt("fsm", "sm", [{"field": "period", "op": "before_period_end", "slot": "as_of"}]),
        agg("stock", "fsm", ["nomenclature_id", "warehouse_id"], [
            {"as": "stock_qty", "fn": "sum", "field": "movement_qty"}]),
        join("j", "demand", "stock", "left",
             [["nomenclature_id", "nomenclature_id"], ["warehouse_id", "warehouse_id"]],
             {"nomenclature_id": "left.nomenclature_id",
              "nomenclature_name": "left.nomenclature_name",
              "warehouse_id": "left.warehouse_id",
              "warehouse_name": "left.warehouse_name",
              "demand_qty": "left.demand_qty",
              "stock_qty": "right.stock_qty"}),
        mp("m1", "j", {"stock_qty": {"coalesce": [{"ref": "stock_qty"}, {"const": 0}]}}),
        mp("m2", "m1", {"shortage": {"sub": [{"ref": "demand_qty"}, {"ref": "stock_qty"}]}}),
        filt("fpos", "m2", [{"field": "shortage", "op": "gt", "value": 0}]),
    ]
    P["shortage_list"] = records(
        "shortage_list", ["warehouse", "as_of", "limit"],
        shortage_base + [
            sort("srt", "fpos", [srt("shortage", "desc"), srt("nomenclature_name")], {"slot": "limit"})],
        {"товар": "nomenclature_name", "склад": "warehouse_name", "нехватка": "shortage"},
        "{товар} — {склад}: не хватает {нехватка}",
        "Shortage of stock for open unfulfilled orders, excluding cancelled/closed and already realized orders.",
    )
    purchases_steps = shortage_base + [
        rel("nom", "nomenclature"),
        join("jn", "fpos", "nom", "left", [["nomenclature_id", "nomenclature_id"]],
             {"nomenclature_name": "left.nomenclature_name",
              "warehouse_name": "left.warehouse_name",
              "shortage": "left.shortage",
              "purchase_price": "right.purchase_price"}),
        mp("m3", "jn", {"total_cost": {"mul": [{"ref": "shortage"}, {"ref": "purchase_price"}]}}),
        sort("srt", "m3", [srt("total_cost", "desc"), srt("nomenclature_name")], {"slot": "limit"}),
    ]
    P["purchases_list"] = records(
        "purchases_list", ["warehouse", "as_of", "limit"], purchases_steps,
        {"товар": "nomenclature_name", "склад": "warehouse_name",
         "нехватка": "shortage", "цена_закупки": "purchase_price",
         "сумма_закупки": "total_cost"},
        "{товар} — {склад}: закупить {нехватка}, цена {цена_закупки:money}, сумма {сумма_закупки:money}",
        "Purchase list derived from open-order shortage with purchase prices.",
    )


    return P
def debtors_program(name: str, *, phone: bool, contact: bool,
                    exclude_period: bool = False, with_period: bool = False,
                    top_object: bool = False, description: str = "") -> dict:
    slots = ["org", "as_of"]
    if exclude_period or with_period:
        slots.append("payment_period")
    if not top_object:
        slots.append("limit")
    steps = [
        rel("sales", "sales"),
        filt("fs", "sales", [
            {"field": "org_id", "op": "in_slot", "slot": "org"},
            {"field": "date", "op": "before_period_end", "slot": "as_of"},
        ]),
        agg("sagg", "fs", ["party_id", "party_name"], [
            {"as": "sales_total", "fn": "sum", "field": "amount"}]),
        rel("pay", "payments"),
        filt("fp", "pay", [
            {"field": "org_id", "op": "in_slot", "slot": "org"},
            {"field": "date", "op": "before_period_end", "slot": "as_of"},
        ]),
        agg("pagg", "fp", ["party_id"], [
            {"as": "paid_total", "fn": "sum", "field": "amount"}]),
        join("j1", "sagg", "pagg", "left", [["party_id", "party_id"]],
             {"party_id": "left.party_id", "party_name": "left.party_name",
              "sales_total": "left.sales_total", "paid_total": "right.paid_total"}),
        mp("m1", "j1", {"paid_total": {"coalesce": [{"ref": "paid_total"}, {"const": 0}]}}),
        mp("m2", "m1", {"debt": {"sub": [
            {"coalesce": [{"ref": "sales_total"}, {"const": 0}]},
            {"ref": "paid_total"}]}}),
        filt("fpos", "m2", [{"field": "debt", "op": "gt", "value": 0}]),
    ]
    cur = "fpos"
    if exclude_period:
        steps += [
            rel("pp", "payments"),
            filt("fpp", "pp", [
                {"field": "org_id", "op": "in_slot", "slot": "org"},
                {"field": "date", "op": "in_period", "slot": "payment_period"},
            ]),
            distinct("pp_distinct", "fpp"),
            sel("pp_party", "pp_distinct", {"party_id": "party_id"}),
            anti("base", "fpos", "pp_party", [["party_id", "party_id"]]),
        ]
        cur = "base"
    elif with_period:
        steps += [
            rel("pp", "payments"),
            filt("fpp", "pp", [
                {"field": "org_id", "op": "in_slot", "slot": "org"},
                {"field": "date", "op": "in_period", "slot": "payment_period"},
            ]),
            distinct("pp_distinct", "fpp"),
            sel("pp_party", "pp_distinct", {"party_id": "party_id"}),
            join("base", "fpos", "pp_party", "inner", [["party_id", "party_id"]],
                 {"party_id": "left.party_id", "party_name": "left.party_name",
                  "debt": "left.debt"}),
        ]
        cur = "base"
    if phone or contact:
        steps += [
            rel("cp", "counterparties"),
            join("jc", cur, "cp", "left", [["party_id", "party_id"]],
                 {"party_id": "left.party_id", "party_name": "left.party_name",
                  "debt": "left.debt", "contact_clean": "right.contact_clean",
                  "phone_norm": "right.phone_norm"}),
        ]
        cur = "jc"
    limit_val = 1 if top_object else {"slot": "limit"}
    steps.append(sort("srt", cur, [srt("debt", "desc"), srt("party_name")], limit_val))
    fields: dict[str, str] = {"контрагент": "party_name", "долг": "debt"}
    if contact:
        fields["контактное_лицо"] = "contact_clean"
    if phone:
        fields["телефон"] = "phone_norm"
    if top_object:
        tpl = "Должник {контрагент}: долг {долг:money} руб."
        if phone:
            tpl += ", телефон {телефон:phone}."
        elif contact:
            tpl += ", контакт {контактное_лицо}."
        return obj(name, slots, steps, fields, tpl, description)
    tpl = "{контрагент} — {долг:money} руб."
    if contact:
        tpl += ", контакт {контактное_лицо}"
    if phone:
        tpl += ", телефон {телефон:phone}"
    return records(name, slots, steps, fields,
                   tpl.replace("{контрагент}", "{контрагент}") , description,
                   empty_template="Должников не найдено.")


def debtor_variants():
    P = {}
    P["debtors_basic"] = debtors_program("debtors_basic", phone=False, contact=False)
    P["debtors_phone"] = debtors_program("debtors_phone", phone=True, contact=False)
    P["debtors_contact_phone"] = debtors_program("debtors_contact_phone", phone=True, contact=True)
    P["debtors_contact"] = debtors_program("debtors_contact", phone=False, contact=True)
    P["top_debtor_basic"] = debtors_program("top_debtor_basic", phone=False, contact=False, top_object=True)
    P["top_debtor_phone"] = debtors_program("top_debtor_phone", phone=True, contact=False, top_object=True)
    P["top_debtor_contact_phone"] = debtors_program(
        "top_debtor_contact_phone", phone=True, contact=True, top_object=True)
    P["top_debtor_contact"] = debtors_program(
        "top_debtor_contact", phone=False, contact=True, top_object=True)
    P["debt_without_payments_basic"] = debtors_program(
        "debt_without_payments_basic", phone=False, contact=False, exclude_period=True,
        description="Positive debtors without any payments in payment_period.")
    P["debt_without_payments_phone"] = debtors_program(
        "debt_without_payments_phone", phone=True, contact=False, exclude_period=True)
    P["debt_without_payments_contact_phone"] = debtors_program(
        "debt_without_payments_contact_phone", phone=True, contact=True, exclude_period=True)
    P["debt_without_payments_contact"] = debtors_program(
        "debt_without_payments_contact", phone=False, contact=True, exclude_period=True)
    P["debt_with_payments_basic"] = debtors_program(
        "debt_with_payments_basic", phone=False, contact=False, with_period=True,
        description="Positive debtors with at least one payment in payment_period.")
    P["debt_with_payments_phone"] = debtors_program(
        "debt_with_payments_phone", phone=True, contact=False, with_period=True)

    # Single party debt.

    return P

def single_party():
    P = {}
    P["debt_party"] = obj(
        "debt_party", ["party", "as_of"],
        [rel("sales", "sales"),
         filt("fs", "sales", [
             {"field": "party_id", "op": "in_slot", "slot": "party"},
             {"field": "date", "op": "before_period_end", "slot": "as_of"}]),
         agg("sagg", "fs", ["party_id", "party_name"], [
             {"as": "sales_total", "fn": "sum", "field": "amount"}]),
         rel("pay", "payments"),
         filt("fp", "pay", [
             {"field": "party_id", "op": "in_slot", "slot": "party"},
             {"field": "date", "op": "before_period_end", "slot": "as_of"}]),
         agg("pagg", "fp", ["party_id"], [
             {"as": "paid_total", "fn": "sum", "field": "amount"}]),
         join("j1", "sagg", "pagg", "left", [["party_id", "party_id"]],
              {"party_name": "left.party_name", "sales_total": "left.sales_total",
               "paid_total": "right.paid_total"}),
         mp("m1", "j1", {"paid_total": {"coalesce": [{"ref": "paid_total"}, {"const": 0}]}}),
         mp("m2", "m1", {"debt": {"sub": [
             {"coalesce": [{"ref": "sales_total"}, {"const": 0}]},
             {"ref": "paid_total"}]}})],
        {"контрагент": "party_name", "долг": "debt"},
        "Долг контрагента {контрагент} составляет {долг:money} руб.",
        "Outstanding balance of one counterparty as of a date.",
    )


    return P

def opening_and_turnover():
    P = {}
    # Reconciliation act.
    P["reconciliation"] = obj(
        "reconciliation", ["party", "period"],
        [rel("s_before", "sales"),
         filt("fs_before", "s_before", [
             {"field": "party_id", "op": "in_slot", "slot": "party"},
             {"field": "date", "op": "before_period_start", "slot": "period"}]),
         agg("a_ob_sales", "fs_before", [], [{"as": "opening_sales", "fn": "sum", "field": "amount"}]),
         mp("m_ob_sales", "a_ob_sales", {
             "opening_sales": {"coalesce": [{"ref": "opening_sales"}, {"const": 0}]},
             "k": {"const": 1}}),
         rel("p_before", "payments"),
         filt("fp_before", "p_before", [
             {"field": "party_id", "op": "in_slot", "slot": "party"},
             {"field": "date", "op": "before_period_start", "slot": "period"}]),
         agg("a_ob_paid", "fp_before", [], [{"as": "opening_paid", "fn": "sum", "field": "amount"}]),
         mp("m_ob_paid", "a_ob_paid", {
             "opening_paid": {"coalesce": [{"ref": "opening_paid"}, {"const": 0}]},
             "k": {"const": 1}}),
         rel("s_in", "sales"),
         filt("fs_in", "s_in", [
             {"field": "party_id", "op": "in_slot", "slot": "party"},
             {"field": "date", "op": "in_period", "slot": "period"}]),
         agg("a_sales", "fs_in", [], [{"as": "sales_period", "fn": "sum", "field": "amount"}]),
         mp("m_sales", "a_sales", {
             "sales_period": {"coalesce": [{"ref": "sales_period"}, {"const": 0}]},
             "k": {"const": 1}}),
         rel("p_in", "payments"),
         filt("fp_in", "p_in", [
             {"field": "party_id", "op": "in_slot", "slot": "party"},
             {"field": "date", "op": "in_period", "slot": "period"}]),
         agg("a_paid", "fp_in", [], [{"as": "paid_period", "fn": "sum", "field": "amount"}]),
         mp("m_paid", "a_paid", {
             "paid_period": {"coalesce": [{"ref": "paid_period"}, {"const": 0}]},
             "k": {"const": 1}}),
         join("j1", "m_ob_sales", "m_ob_paid", "left", [["k", "k"]],
              {"k": "left.k", "opening_sales": "left.opening_sales",
               "opening_paid": "right.opening_paid"}),
         join("j2", "j1", "m_sales", "left", [["k", "k"]],
              {"k": "left.k", "opening_sales": "left.opening_sales",
               "opening_paid": "left.opening_paid", "sales_period": "right.sales_period"}),
         join("j3", "j2", "m_paid", "left", [["k", "k"]],
              {"k": "left.k",
               "opening_sales": "left.opening_sales",
               "opening_paid": "left.opening_paid",
               "sales_period": "left.sales_period",
               "paid_period": "right.paid_period"}),
         mp("m_open", "j3", {"opening": {"sub": [
             {"ref": "opening_sales"}, {"ref": "opening_paid"}]}}),
         mp("m_close", "m_open", {"closing": {"sub": [
             {"add": [{"ref": "opening"}, {"ref": "sales_period"}]},
             {"ref": "paid_period"}]}}),
         rel("cp", "counterparties"),
         filt("fcp", "cp", [{"field": "party_id", "op": "in_slot", "slot": "party"}]),
         sel("cp_sel", "fcp", {"party_name": "name"}),
         mp("cp_key", "cp_sel", {"k": {"const": 1}}),
         join("jfinal", "m_close", "cp_key", "left", [["k", "k"]],
              {"party_name": "right.party_name",
               "opening": "left.opening",
               "sales_period": "left.sales_period",
               "paid_period": "left.paid_period",
               "closing": "left.closing"})],
        {"контрагент": "party_name", "входящий_остаток": "opening",
         "реализации": "sales_period", "оплаты": "paid_period",
         "исходящий_остаток": "closing"},
        "Акт сверки с {контрагент}: входящий остаток {входящий_остаток:money} руб., реализации {реализации:money} руб., оплаты {оплаты:money} руб., исходящий остаток {исходящий_остаток:money} руб.",
        "Reconciliation: opening balance, period sales, period payments, closing balance.",
    )


    return P

def sum_payroll():
    P = {}
    P["salary_total"] = salary_program(
        "salary_total", ["org", "period"], True, False)

    return P

def maximum_order():
    P = {}
    def largest_order_program(name: str, party_type: str | None, with_contact: bool) -> dict:
        where = [
            {"field": "posted", "op": "eq", "value": 1},
            {"field": "deleted", "op": "eq", "value": 0},
            {"field": "date", "op": "in_period", "slot": "period"},
        ]
        if party_type:
            where.append({"field": "party_type", "op": "eq", "value": party_type})
        steps = [
            rel("o", "orders"),
            filt("f", "o", where),
            rel("cp", "counterparties"),
            join("j", "f", "cp", "left", [["party_id", "party_id"]],
                 {"party_name": "left.party_name", "number": "left.number",
                  "amount": "left.amount", "contact_clean": "right.contact_clean",
                  "phone_norm": "right.phone_norm"}),
            sort("srt", "j", [srt("amount", "desc"), srt("number")], 1),
        ]
        if with_contact:
            return obj(name, ["period"], steps,
                       {"контрагент": "party_name", "заказ": "number",
                        "контактное_лицо": "contact_clean", "телефон": "phone_norm"},
                       "Самый крупный заказ {заказ} у {контрагент}; контакт: {контактное_лицо}, телефон {телефон:phone}.",
                       "Largest valid order with contact person and normalized phone.")
        return obj(name, ["period"], steps,
                   {"контрагент": "party_name", "заказ": "number"},
                   "Самый крупный заказ {заказ} у {контрагент}.",
                   "Largest valid order without unnecessary contact fields.")

    for suffix, role_val in [("legal", "Юридическое лицо"),
                             ("individual", "Физическое лицо"),
                             ("ip", "Индивидуальный предприниматель"),
                             ("any", None)]:
        P[f"largest_order_{suffix}_contact"] = largest_order_program(
            f"largest_order_{suffix}_contact", role_val, True)
        P[f"largest_order_{suffix}_basic"] = largest_order_program(
            f"largest_order_{suffix}_basic", role_val, False)


    return P

def party_details():
    P = {}
    def party_program(name: str, fields: dict[str, str], template: str) -> dict:
        steps = [
            rel("cp", "counterparties"),
            filt("f", "cp", [{"field": "party_id", "op": "in_slot", "slot": "party"}]),
            sort("srt", "f", [srt("code")], 1),
        ]
        return obj(name, ["party"], steps, fields, template,
                   "Requested fields of one counterparty only.")

    P["party_name"] = party_program(
        "party_name", {"контрагент": "name"}, "Контрагент: {контрагент}.")
    P["party_phone"] = party_program(
        "party_phone", {"контрагент": "name", "телефон": "phone_norm"},
        "Контрагент: {контрагент}, телефон {телефон:phone}.")
    P["party_email"] = party_program(
        "party_email", {"контрагент": "name", "электронная_почта": "email"},
        "Контрагент: {контрагент}, электронная почта {электронная_почта}.")
    P["party_contact"] = party_program(
        "party_contact", {"контрагент": "name", "контактное_лицо": "contact_clean"},
        "Контрагент: {контрагент}, контактное лицо {контактное_лицо}.")
    P["party_contact_phone"] = party_program(
        "party_contact_phone", {"контрагент": "name", "контактное_лицо": "contact_clean",
                                "телефон": "phone_norm"},
        "Контрагент: {контрагент}, контактное лицо {контактное_лицо}, телефон {телефон:phone}.")
    P["party_contact_email"] = party_program(
        "party_contact_email", {"контрагент": "name", "контактное_лицо": "contact_clean",
                                "электронная_почта": "email"},
        "Контрагент: {контрагент}, контактное лицо {контактное_лицо}, электронная почта {электронная_почта}.")
    P["party_full"] = party_program(
        "party_full", {"контрагент": "name", "контактное_лицо": "contact_clean",
                       "телефон": "phone_norm", "электронная_почта": "email"},
        "Контрагент: {контрагент}, контактное лицо {контактное_лицо}, телефон {телефон:phone}, электронная почта {электронная_почта}.")


    return P

def order_join_contacts():
    P = {}
    P["order_contact"] = obj(
        "order_contact", ["order"],
        [rel("o", "orders"),
         filt("f", "o", [{"field": "order_id", "op": "in_slot", "slot": "order"}]),
         rel("cp", "counterparties"),
         join("j", "f", "cp", "left", [["party_id", "party_id"]],
              {"number": "left.number", "party_name": "left.party_name",
               "contact_clean": "right.contact_clean", "phone_norm": "right.phone_norm"}),
         sort("srt", "j", [srt("number")], 1)],
        {"заказ": "number", "контрагент": "party_name",
         "контактное_лицо": "contact_clean", "телефон": "phone_norm"},
        "Заказ {заказ} — {контрагент}; контакт: {контактное_лицо}, телефон {телефон:phone}.",
        "Contact details for a specific order.",
    )


    return P

def birth_month():
    P = {}
    def birthdays_program(name: str, relation: str, fields: dict[str, str], template: str,
                          with_phone: bool = False) -> dict:
        where = [{"field": "birth_month", "op": "eq_slot", "slot": "month"}]
        if relation == "counterparties":
            where.insert(0, {"field": "deleted", "op": "eq", "value": 0})
        return records(
            name, ["month", "limit"],
            [rel("r", relation), filt("f", "r", where),
             sort("srt", "f", [srt("birth_day"), srt("name")], {"slot": "limit"})],
            fields, template, "People with a birthday in the given month.",
            empty_template="Нет дней рождения в этом месяце.",
        )

    P["birthdays_parties"] = birthdays_program(
        "birthdays_parties", "counterparties",
        {"фио": "name", "дата_рождения": "birth_date"},
        "{фио} — {дата_рождения:date}")
    P["birthdays_parties_phone"] = birthdays_program(
        "birthdays_parties_phone", "counterparties",
        {"фио": "name", "дата_рождения": "birth_date", "телефон": "phone_norm"},
        "{фио} — {дата_рождения:date}, телефон {телефон:phone}")
    P["birthdays_employees"] = birthdays_program(
        "birthdays_employees", "employees",
        {"фио": "name", "должность": "position", "дата_рождения": "birth_date"},
        "{фио} ({должность}) — {дата_рождения:date}")


    return P

def match_phone_name():
    P = {}
    # --- Duplicates --------------------------------------------------------
    P["duplicates"] = records(
        "duplicates", ["limit"],
        [rel("d", "duplicate_candidates"),
         filt("f", "d", [
             {"field": "same_phone", "op": "eq", "value": 1},
             {"field": "same_surname", "op": "eq", "value": 1},
             {"field": "same_initial", "op": "eq", "value": 1},
         ]),
         sort("srt", "f", [srt("left_code"), srt("right_code")], {"slot": "limit"})],
        {"код_1": "left_code", "код_2": "right_code"},
        "Карточки {код_1} и {код_2}",
        "Confirmed duplicate counterparty card pairs (same phone, surname and first-name initial).",
        empty_template="Дублей не найдено.",
    )


    return P

def address_events():
    P = {}
    P["address_requests"] = records(
        "address_requests", ["event_period", "limit"],
        [rel("e", "events"),
         filt("f", "e", [
             {"field": "event_type", "op": "eq", "value": "address_request"},
             {"field": "event_date", "op": "in_period", "slot": "event_period"},
         ]),
         sel("s", "f", {"order_number": "order_number", "party_name": "party_name",
                        "new_address": "new_address"}),
         distinct("dst", "s"),
         sort("srt", "dst", [srt("order_number")], {"slot": "limit"})],
        {"заказ": "order_number", "контрагент": "party_name", "адрес": "new_address"},
        "{заказ} — {контрагент}: {адрес}",
        "Incoming address clarification requests with the new address.",
        empty_template="Запросов адреса не найдено.",
    )

    return P

def resolve_sender():
    P = {}
    P["unsigned_sender"] = obj(
        "unsigned_sender", ["event_period"],
        [rel("e", "events"),
         filt("f", "e", [
             {"field": "event_type", "op": "eq", "value": "unsigned_message"},
             {"field": "event_date", "op": "in_period", "slot": "event_period"},
         ]),
         sort("srt", "f", [srt("event_date")], 1)],
        {"контрагент": "resolved_party_name", "телефон": "resolved_phone"},
        "Автор сообщения: {контрагент}, телефон {телефон:phone}.",
        "Resolved sender of an unsigned incoming message.",
    )

    return P

def sum_invoice_lines():
    P = {}
    P["invoice_list"] = records(
        "invoice_list", ["message", "limit"],
        [rel("it", "invoice_items"),
         filt("f", "it", [{"field": "message_id", "op": "in_slot", "slot": "message"}]),
         agg("tot", "f", [], [{"as": "total", "fn": "sum", "field": "line_total"}]),
         sort("srt", "f", [srt("line_number")], {"slot": "limit"})],
        {"товар": "nomenclature_name", "количество": "quantity",
         "единица": "unit", "цена": "unit_price", "сумма": "line_total"},
        "{товар} — {количество} {единица} × {цена:money} = {сумма:money} руб.",
        "Invoice lines parsed from a client letter.",
        empty_template="Позиций не найдено.",
    )
    P["invoice_list"]["output"].update({
        "footer_from": "tot",
        "footer_fields": {"итого": "total"},
        "footer_template": "Итого по счёту: {итого:money} руб.",
    })

    return P

def order_minus_payments():
    P = {}
    P["payment_reminder"] = obj(
        "payment_reminder", ["order"],
        [rel("o", "orders"),
         filt("fo", "o", [{"field": "order_id", "op": "in_slot", "slot": "order"}]),
         rel("s", "sales"),
         filt("fs", "s", [{"field": "order_id", "op": "in_slot", "slot": "order"}]),
         agg("sa", "fs", ["order_id"], [{"as": "sale_total", "fn": "sum", "field": "amount"}]),
         rel("p", "payments"),
         filt("fp", "p", [{"field": "order_id", "op": "in_slot", "slot": "order"}]),
         agg("pa", "fp", ["order_id"], [{"as": "paid_total", "fn": "sum", "field": "amount"}]),
         join("j1", "fo", "sa", "left", [["order_id", "order_id"]],
              {"order_id": "left.order_id", "number": "left.number",
               "party_name": "left.party_name", "sale_total": "right.sale_total"}),
         join("j2", "j1", "pa", "left", [["order_id", "order_id"]],
              {"number": "left.number", "party_name": "left.party_name",
               "sale_total": "left.sale_total", "paid_total": "right.paid_total"}),
         mp("m1", "j2", {
             "sale_total": {"coalesce": [{"ref": "sale_total"}, {"const": 0}]},
             "paid_total": {"coalesce": [{"ref": "paid_total"}, {"const": 0}]},
         }),
         mp("m2", "m1", {"debt": {"sub": [{"ref": "sale_total"}, {"ref": "paid_total"}]}})],
        {"заказ": "number", "контрагент": "party_name", "долг": "debt"},
        "Здравствуйте, {контрагент}! Напоминаем об оплате заказа {заказ} на сумму {долг} руб.",
        "Draft payment reminder using the order's outstanding balance.",
    )


    return P
