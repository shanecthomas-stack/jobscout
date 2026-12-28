from datetime import date

from jobscout import board, config, db, ingest, ui


def job(name, **values):
    return {"company": name, "score": 50} | values


def names(jobs, sort, reverse=False):
    return "".join(j["company"] for j in board.order(jobs, sort, reverse))


def test_found_sorts_by_day_both_ways_with_ties_by_score():
    jobs = [job("a", first_seen="2026-12-20"), job("b", first_seen="2026-12-28", score=60),
            job("c", first_seen="2026-12-28T09:00:00", score=90), job("d", first_seen=None)]
    assert names(jobs, "found") == "cbad"
    assert names(jobs, "found", True) == "acbd"


def test_applied_sorts_both_ways_and_missing_dates_stay_last():
    jobs = [job("a", applied_at="2026-12-21T09:00:00"), job("b"), job("c", applied_at="2026-12-28T13:00:00"),
            job("d", applied_at="2026-12-28T12:00:00")]
    assert names(jobs, "applied") == "cdab"
    assert names(jobs, "applied", True) == "adcb"


def test_follow_up_starts_with_the_soonest():
    jobs = [job("a", next_date="2027-01-05"), job("b", next_date=""), job("c", next_date="2026-12-29")]
    assert names(jobs, "follow_up") == "cab"
    assert names(jobs, "follow_up", True) == "acb"


def test_every_list_has_usable_sorts():
    for status in db.LABEL:
        assert set(board.choices(status)) <= set(board.SORTS) and set(board.SORTS) == set(board.FIELD)
        assert board.current(config.load(), status) == (board.choices(status)[0], False)


def test_choice_is_remembered_per_list():
    board.remember("applied", "found", True)
    board.remember("new", "found", False)
    assert board.current(config.load(), "applied") == ("found", True)
    assert board.current(config.load(), "new") == ("found", False)
    assert board.current(config.load(), "shortlisted") == ("score", False)


def test_unusable_saved_choice_falls_back():
    for bad in ("x", {"new": "x"}, {"new": {"sort": "follow_up"}}, {"new": {"sort": ["found"]}}):
        assert board.current({"board": bad}, "new") == ("score", False)


def test_stage_date_is_the_latest_move_into_the_current_list():
    job_id = ingest.add_manual("Acme", "Engineer")
    with db.connect() as con:
        for at, to in (("2026-01-02", "screening"), ("2026-01-05", "applied"), ("2026-01-09", "screening")):
            db.add_event(con, job_id, "status", "", None, to, at=at)
        con.execute("UPDATE jobs SET status='screening' WHERE id=?", (job_id,))
    assert db.job(job_id)["stage_at"] == "2026-01-09"


def test_tile_shows_when_the_job_was_found():
    year = date.today().year
    assert "found Mar 04<" in ui.chips({"first_seen": f"{year}-03-04"})
    assert f"found Mar 04, {year - 1}<" in ui.chips({"first_seen": f"{year - 1}-03-04"})
    assert "found" not in ui.chips({"first_seen": None})
    moved = {"stage_at": f"{year}-03-05T10:00:00"}
    assert "moved here Mar 05<" in ui.chips(moved, moved=True) and "moved" not in ui.chips(moved)
