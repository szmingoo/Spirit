import unittest

from spirit_company.commands import CommandKind, parse_command_subject


class CommandParserTests(unittest.TestCase):
    def test_market_command_with_chinese_brackets(self):
        command = parse_command_subject("【公司指令】【市场调研】寻找能赚钱的工业AI需求")
        self.assertIsNotNone(command)
        self.assertEqual(CommandKind.MARKET_RESEARCH, command.kind)
        self.assertEqual("寻找能赚钱的工业AI需求", command.instruction)

    def test_ascii_brackets_are_compatible(self):
        command = parse_command_subject("[公司指令][市场调研] 跨境电商")
        self.assertIsNotNone(command)
        self.assertEqual(CommandKind.MARKET_RESEARCH, command.kind)

    def test_approval_extracts_report_id_and_note(self):
        command = parse_command_subject(
            "【公司指令】【批准研发】mr-a1b2c3d4e5 先做两周MVP"
        )
        self.assertIsNotNone(command)
        self.assertEqual(CommandKind.APPROVE_RD, command.kind)
        self.assertEqual("MR-A1B2C3D4E5", command.market_task_id)
        self.assertEqual("先做两周MVP", command.instruction)

    def test_non_command_is_ignored(self):
        self.assertIsNone(parse_command_subject("【市场报告】周报"))
        self.assertIsNone(parse_command_subject("【公司指令】【市场调研】"))


if __name__ == "__main__":
    unittest.main()

