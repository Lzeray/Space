import pytest

from src.evaluation.result import compare_answer, compare_exact, text_contains_facts


def test_exact_scalar_and_object():
    assert compare_exact(10, 10).ok
    assert not compare_exact(10, 11).ok
    assert compare_exact({"a": 1, "b": "x"}, {"b": "x", "a": 1}).ok
    assert not compare_exact({"a": 1}, {"a": 1, "b": 2}).ok
    assert not compare_exact({"a": 1}, {"a": 2}).ok


def test_list_rejects_extra_and_duplicates_but_ignores_order():
    expected = [{"заказ": "СС-1", "сумма": 10}, {"заказ": "СС-2", "сумма": 20}]
    swapped = list(reversed(expected))
    assert compare_exact(expected, swapped).ok
    assert not compare_exact(expected, expected + [expected[0]]).ok
    assert not compare_exact(expected, [expected[0]]).ok


def test_q25_mode_orders_and_diagnostic_counterparty():
    expected = [
        {"заказ": "СС-1", "контрагент": "A"},
        {"заказ": "СС-2", "контрагент": "B"},
    ]
    actual = [
        {"заказ": "СС-2", "контрагент": "B"},
        {"заказ": "СС-1", "контрагент": "A"},
    ]
    res = compare_answer(expected, actual, mode="orders_only")
    assert res.ok and res.diagnostics["counterparty_ok"]
    wrong_cp = [
        {"заказ": "СС-2", "контрагент": "B"},
        {"заказ": "СС-1", "контрагент": "WRONG"},
    ]
    res2 = compare_answer(expected, wrong_cp, mode="orders_only")
    assert res2.ok and not res2.diagnostics["counterparty_ok"]
    assert len(res2.diagnostics["counterparty_mismatches"]) == 1
    extra = actual + [{"заказ": "СС-3", "контрагент": "C"}]
    assert not compare_answer(expected, extra, mode="orders_only").ok
    dup = actual + [actual[0]]
    assert not compare_answer(expected, dup, mode="orders_only").ok


def test_text_facts():
    res = text_contains_facts("Заказ СС-1, долг 100 руб.", required=["СС-1", "100 руб."], forbidden=["оплачено"])
    assert res.ok
    assert not text_contains_facts("Заказ СС-1", required=["СС-1", "100 руб."]).ok
    assert not text_contains_facts("Заказ СС-1, долг 100 руб., оплачено", required=["СС-1"], forbidden=["оплачено"]).ok


def test_unknown_mode_rejected():
    with pytest.raises(ValueError):
        compare_answer(1, 1, mode="mystery")
