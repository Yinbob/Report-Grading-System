from app.core.document_structure.section_matcher import SectionMatcher


def test_fallback_prefers_longer_heading_over_short_stub():
    docs = ["参考文献", "参考文献（至少10篇）", "应用案例及分析", "应用案例及分析（至少2个）"]
    rules = ["参考文献", "应用案例及分析"]
    m = SectionMatcher.fallback_heading_match(docs, rules)
    assert m["参考文献（至少10篇）"] == "参考文献"
    assert m["应用案例及分析（至少2个）"] == "应用案例及分析"


def test_collapse_removes_short_when_long_also_mapped():
    rules = ["参考文献", "应用案例及分析"]
    docs = [
        "参考文献",
        "参考文献（至少10篇）",
        "应用案例及分析",
        "应用案例及分析（至少2个）",
    ]
    raw = {
        "参考文献": "参考文献",
        "参考文献（至少10篇）": "参考文献",
        "应用案例及分析": "应用案例及分析",
        "应用案例及分析（至少2个）": "应用案例及分析",
    }
    fixed = SectionMatcher.collapse_to_longest_heading_per_rule(raw, docs, rules)
    assert fixed["参考文献（至少10篇）"] == "参考文献"
    assert fixed["应用案例及分析（至少2个）"] == "应用案例及分析"
    assert "参考文献" not in fixed
    assert "应用案例及分析" not in fixed


def test_collapse_replaces_stub_only_mapping_with_long():
    rules = ["参考文献", "应用案例及分析"]
    docs = [
        "参考文献",
        "参考文献（至少10篇）",
        "应用案例及分析",
        "应用案例及分析（至少2个）",
    ]
    raw = {"参考文献": "参考文献", "应用案例及分析": "应用案例及分析"}
    fixed = SectionMatcher.collapse_to_longest_heading_per_rule(raw, docs, rules)
    assert fixed["参考文献（至少10篇）"] == "参考文献"
    assert fixed["应用案例及分析（至少2个）"] == "应用案例及分析"
    assert "参考文献" not in fixed
    assert "应用案例及分析" not in fixed


def test_fallback_exact_one_to_one():
    docs = ["专业术语列表", "发展历史", "参考文献"]
    rules = ["参考文献", "发展历史", "专业术语列表"]
    m = SectionMatcher.fallback_heading_match(docs, rules)
    assert m["专业术语列表"] == "专业术语列表"
    assert m["发展历史"] == "发展历史"
    assert m["参考文献"] == "参考文献"


def test_fallback_normalize_whitespace():
    docs = ["参 考 文 献"]
    rules = ["参考文献"]
    m = SectionMatcher.fallback_heading_match(docs, rules)
    assert m["参 考 文 献"] == "参考文献"
