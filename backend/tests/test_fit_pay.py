from app.fit import pay_from_fit
from app.tables import Application


def row(fit_json, pay="CAD 100-200k"):
    return Application(company="ZOVU", role="Intern", jd_text="x", fit_score=9, fit_reasoning="",
                       status="saved", fit_json=fit_json, info={"pay": pay, "posted": "1 week ago"})


def test_unpaid_posting_replaces_a_match_pay():
    r = row({"unpaid": True, "pay": "Unpaid"})
    pay_from_fit(r)
    assert r.info == {"pay": "Unpaid", "posted": "1 week ago"}


def test_stated_pay_replaces_and_silence_keeps():
    r = row({"pay": "USD 40/hour"})
    pay_from_fit(r)
    assert r.info["pay"] == "USD 40/hour"
    r = row({"pay": ""})
    pay_from_fit(r)
    assert r.info["pay"] == "CAD 100-200k"
