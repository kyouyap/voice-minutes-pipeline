import json
import unittest

from tests.voice_minutes.components.test_records import record_fixture
from voice_minutes.integrations import page_payload
from voice_minutes.rendering import record_blocks


def visible_text(blocks):
    values = []
    for block in blocks:
        body = block[block["type"]]
        values.extend(t["text"]["content"] for t in body.get("rich_text", []))
        values.extend(visible_text(body.get("children", [])))
    return values


class RenderingTests(unittest.TestCase):
    def test_internal_evidence_never_appears_in_reading_copy(self):
        record = record_fixture("期限は12日です。1時間歩きました。")
        record["sources"][0].update(time_start=10, time_end=20)
        text = "\n".join(visible_text(record_blocks(record)))
        for forbidden in ("S000001", "E000001", "原文ID", "根拠:", "00:10", "確認方法"):
            self.assertNotIn(forbidden, text)
        self.assertIn("期限は12日です。", text)
        self.assertIn("1時間歩きました。", text)
        self.assertIn("話者不明", text)

    def test_category_specific_headings_and_empty_action_sections(self):
        for category, headings in {
            "打ち合わせ": ("決定事項", "ToDo"),
            "家族": ("合意したこと・約束", "ToDo"),
            "アイデア": ("採用・決定したこと", "次の行動"),
            "雑談": ("決定・約束", "ToDo"),
        }.items():
            with self.subTest(category=category):
                record = record_fixture()
                record["summary"]["category"] = category
                text = "\n".join(visible_text(record_blocks(record)))
                for heading in headings:
                    self.assertIn(heading, text)
                self.assertIn("文字起こし上、明示された事項なし", text)

    def test_real_reply_blocks_keep_three_levels_and_utterance_order(self):
        record = record_fixture("予算3万円です。高すぎませんか。まだ相談中です。")
        entries = record["sections"][0]["entries"]
        entries[1]["reply_to"] = "E000001"
        entries[2]["reply_to"] = "E000002"
        blocks = record_blocks(record)
        root = next(
            b
            for b in blocks
            if b["type"] == "bulleted_list_item"
            and "予算3万円です。" in "".join(visible_text([b]))
        )
        child = root["bulleted_list_item"]["children"][0]
        grandchild = child["bulleted_list_item"]["children"][0]
        self.assertIn("高すぎませんか。", "".join(visible_text([child])))
        self.assertIn("まだ相談中です。", "".join(visible_text([grandchild])))
        self.assertNotIn("children", grandchild["bulleted_list_item"])

    def test_revisited_topic_is_not_reordered_or_merged(self):
        record = record_fixture("最初の相談です。別の案です。元の相談に戻ります。")
        entries = record["sections"][0]["entries"]
        record["sections"] = [
            {"topic": "週末", "category": "家族", "entries": entries[:1]},
            {"topic": "アプリの案", "category": "アイデア", "entries": entries[1:2]},
            {"topic": "週末の続き", "category": "家族", "entries": entries[2:]},
        ]
        text = "\n".join(visible_text(record_blocks(record)))
        self.assertLess(text.index("最初の相談です。"), text.index("別の案です。"))
        self.assertLess(text.index("別の案です。"), text.index("元の相談に戻ります。"))
        self.assertIn("週末の続き", text)

    def test_reply_to_a_closed_branch_stays_in_chronological_order(self):
        record = record_fixture("最初の質問です。別の発言です。最初への回答です。")
        entries = record["sections"][0]["entries"]
        entries[2]["reply_to"] = "E000001"
        text = "\n".join(visible_text(record_blocks(record)))
        self.assertLess(text.index("最初の質問です。"), text.index("別の発言です。"))
        self.assertLess(text.index("別の発言です。"), text.index("最初への回答です。"))
        self.assertEqual(entries[2]["reply_to"], "E000001")

    def test_highlights_from_other_categories_and_ambiguous_terms_remain(self):
        record = record_fixture()
        record["summary"]["category"] = "雑談"
        record["summary"]["highlights"] = [
            {"kind": "ideas", "text": "一覧化の案も出た。", "entry_ids": ["E000001"]}
        ]
        record["summary"]["uncertainties"] = [
            {"text": "製品名は［聞き取り不明］。", "entry_ids": ["E000002"]}
        ]
        text = "\n".join(visible_text(record_blocks(record)))
        self.assertIn("一覧化の案も出た。", text)
        self.assertIn("製品名は［聞き取り不明］。", text)

    def test_new_page_starts_small_with_readable_date(self):
        payload = page_payload(
            "source", "private-job-id", "2026-10-24T19:00:00+09:00", record_fixture()
        )
        self.assertEqual(
            payload["properties"]["録音日時"]["date"]["start"], "2026-10-24"
        )
        self.assertEqual(len(payload["children"]), 1)
        self.assertIn(
            "記録を整理中", json.dumps(payload["children"], ensure_ascii=False)
        )
        self.assertNotIn(
            "private-job-id", json.dumps(payload["children"], ensure_ascii=False)
        )


if __name__ == "__main__":
    unittest.main()
