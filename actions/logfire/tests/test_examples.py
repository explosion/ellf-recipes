from ellf_logfire.examples import draw_sample, merge_duplicates, to_example


def test_other_columns_are_added_to_meta():
    row = {
        "span_id": "s1",
        "text": "Hello",
        "model": "some-model",
        "messages": '[{"role": "user"}]',
        "ticket": "0123",
        "note": "[not JSON",
        "score": 0,
        "empty": "",
        "missing": None,
    }
    assert to_example(row) == {
        "text": "Hello",
        "meta": {
            "span_id": "s1",
            "model": "some-model",
            "messages": [{"role": "user"}],
            "ticket": "0123",
            "note": "[not JSON",
            "score": 0,
        },
    }


def test_rows_without_text_are_skipped():
    assert to_example({"span_id": "s1"}) is None
    assert to_example({"span_id": "s1", "text": " \n"}) is None


def test_duplicates_are_counted():
    examples = [{"text": t, "meta": {"span_id": i}} for i, t in enumerate("aba")]
    assert merge_duplicates(examples) == [
        {"text": "a", "meta": {"span_id": 0, "copies": 2}},
        {"text": "b", "meta": {"span_id": 1}},
    ]


def test_samples_are_reproducible():
    examples = [{"text": str(i), "meta": {}} for i in range(100)]
    sample = draw_sample(examples, 10, seed=1)
    assert len(sample) == 10
    assert sample == draw_sample(examples, 10, seed=1)
    assert sample != draw_sample(examples, 10, seed=2)
    assert draw_sample(examples, 0) == examples
    assert len(draw_sample(examples, 1000, exclude_texts={"0", "1"})) == 98
