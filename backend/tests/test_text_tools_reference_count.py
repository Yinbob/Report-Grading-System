"""count_reference_entries 续行合并与关键词补充的回归测试。"""
from app.utils.text_tools import count_reference_entries


def test_multiline_ref_not_double_counted():
    block = """Bos, J., Ducas, L., Kiltz, E., Lepoint, T., Lyubashevsky, V., Schanck, J.M., Schwabe, P., Seiler, G., Stehlé, D. CRYSTALS – Kyber: a CCA-secure module-lattice-based KEM. IEEE European Symposium on Security and Privacy (EuroSP), 2018, 353-367.
353-367.
Additional IEEE line that should merge."""
    assert count_reference_entries(block) == 1


def test_ten_plain_english_bibliography_lines():
    lines = [
        f"Smith{i}, J., Doe, A. Kyber-related paper {i}. IEEE Transactions on Test, 2020, {i}00-{i}99."
        for i in range(10)
    ]
    assert count_reference_entries("\n".join(lines)) == 10


def test_chinese_author_variants_counted():
    t = (
        "张峰，庄严，于乐，等。抗量子密码研究现状及展望 [J]. 信息通信技术与政策，2025, 51 (7): 92-96.\n"
        "胡磊。后量子公钥密码研究的问题与挑战 [J]. 密码学报 (中英文), 2025, (2): 1-2.\n"
        "刘亚敏，李祥学，刘晗林。基于格的后量子密钥交换研究 [J]. 密码学报，2017, 4 (5): 485-497."
    )
    assert count_reference_entries(t) == 3


def test_markdown_reference_table():
    md = """| 序号 | 论文题目 | 作者 | 杂志名称 | 出版年代 |
| --- | --- | --- | --- | --- |
| 1 | Yet Another Improvement | Junhao Huang | IEEE TIFS | 2024 |
| 2 | HI-Kyber | Xinyi Ji | IEEE TPDS | 2024 |
| 3 | PQC Acceleration | Naina Gupta | IEEE TPDS | 2021 |"""
    assert count_reference_entries(md) == 3


def test_numbered_bracket_list():
    text = """[1] First paper. Journal of X, 2020.
[2] Second paper. Conference Y, 2021."""
    assert count_reference_entries(text) == 2


def test_compact_author_line_without_ieee_or_bracket_still_one_entry():
    """无 [J]/IEEE 等弱线索、但为英文著录起行时须计为一条（与 _is_strong_new_reference_line 一致）。"""
    t = (
        "Bos, J., Ducas, L. CRYSTALS – Kyber. EuroSP, 2018, 353-367.\n"
        "Botros,L.,Kannwischer,M.J.,Schwabe,P.Memory-Efficient Kyber. Progress in Cryptology – AFRICACRYPT 2019, 209-228."
    )
    assert count_reference_entries(t) == 2
