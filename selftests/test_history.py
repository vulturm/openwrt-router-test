from devtest import history


def record(image, uptime_s):
    return {"image": image, "uptime_s": uptime_s}


def test_an_image_is_compared_with_another_at_a_similar_uptime():
    records = [record("old", 300), record("old", 7200), record("new", 400)]
    assert history.previous_image(records, record("new", 500)) == records[0]
    assert history.previous_image(records, record("new", 8000)) == records[1]
    assert history.previous_image(records, record("new", 40000)) is None


def test_past_a_day_any_two_compare():
    assert history.similar_uptime(90000, 900000)
    assert not history.similar_uptime(3600, 90000)


def test_records_survive_a_round_trip_and_a_broken_line(tmp_path):
    path = tmp_path / "d" / "history.jsonl"
    history.append(path, record("a", 1))
    with path.open("a") as f:
        f.write("{broken\n")
    history.append(path, record("b", 2))
    assert [r["image"] for r in history.load(path)] == ["a", "b"]
