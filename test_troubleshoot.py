import sys
from types import ModuleType

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")

import troubleshoot


def test_run_loads_questions_in_order_and_reports_failures(monkeypatch):
    class StubTroubleshooter:
        def __init__(self, quitfn=None, parent=None):
            self.questions = []
            self.errors = []

        def _report_traceback(self):
            self.errors.append(sys.exc_info()[0])

    class FirstQuestion:
        def __init__(self, wizard):
            wizard.questions.append(self)

    class SecondQuestion:
        def __init__(self, wizard):
            wizard.questions.append(self)

    class FailingQuestion:
        def __init__(self, wizard):
            raise RuntimeError("question construction failed")

    for question_type in (FirstQuestion, SecondQuestion, FailingQuestion):
        name = question_type.__name__
        qualified_name = f"troubleshoot.{name}"
        module = ModuleType(qualified_name)
        setattr(module, name, question_type)
        monkeypatch.setitem(sys.modules, qualified_name, module)

    monkeypatch.setattr(troubleshoot, "Troubleshooter", StubTroubleshooter)
    monkeypatch.setattr(troubleshoot, "QUESTIONS", [
        "FirstQuestion", "MissingQuestion", "FailingQuestion",
        "SecondQuestion", "FirstQuestion",
    ])

    wizard = troubleshoot.run()

    assert [type(question) for question in wizard.questions] == [
        FirstQuestion, SecondQuestion, FirstQuestion,
    ]
    assert wizard.questions[0] is not wizard.questions[2]
    assert wizard.errors == [ModuleNotFoundError, RuntimeError]
