def test_show_cards_picks_by_rank_orders_by_expiry():
    from core.ranking import BY_EV, BY_EXPIRY, show_cards
    cards = [{"ticker": "A", "ev_rank": 1, "expiry1": "2027-02-20", "report": {"report_date": "2027-02-18"}},
             {"ticker": "B", "ev_rank": 2, "expiry1": "2027-01-16", "report": {"report_date": "2027-01-14"}},
             {"ticker": "C", "ev_rank": 3, "expiry1": "2027-01-16", "report": {"report_date": "2027-01-13"}},
             {"ticker": "D", "ev_rank": 4, "expiry1": "2027-01-09", "report": {"report_date": "2027-01-07"}}]
    # top 3 by rank are A, B, C; D (nearest expiry, worst rank) is not shown
    assert [c["ticker"] for c in show_cards(cards, 3)] == ["C", "B", "A"]
    assert [c["ticker"] for c in show_cards(cards, 3, BY_EXPIRY)] == ["C", "B", "A"]
    assert [c["ticker"] for c in show_cards(cards, 3, BY_EV)] == ["A", "B", "C"]
    assert [c["ticker"] for c in show_cards(cards, 10)] == ["D", "C", "B", "A"]

