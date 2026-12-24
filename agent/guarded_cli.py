"""Freefall child entry point. Only this short-lived process uses the guarded executor."""
import unicodedata

from freefall.act import executor
from freefall.brain.loop import STOPPED_BEFORE_SEND


class GuardedExecutor(executor.Executor):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.typed = set()
        self.last_submit = False

    async def execute(self, cmd, frame):
        verb = cmd.verb
        text = ""
        if verb in ("type", "el_type"):
            text = unicodedata.normalize("NFC", str(cmd.args.get("text", ""))).strip()
        keys = set(cmd.args.get("keys", []))
        submit = verb == "press" and bool(keys & {"return", "enter"}) and "shift" not in keys
        if self.live and ((text and text in self.typed) or (submit and self.last_submit)):
            self.killswitch.trigger("remote_duplicate_blocked")
            return executor.ExecResult(cmd, error=STOPPED_BEFORE_SEND)
        result = await super().execute(cmd, frame)
        if result.injected:
            if text:
                self.typed.add(text)
            if text or verb in ("click", "double", "right_click", "el_click"):
                self.last_submit = False
            if submit:
                self.last_submit = True
        return result


if __name__ == "__main__":
    # cli.run imports Executor lazily. Preserve all native gating, release and abort paths.
    executor.Executor = GuardedExecutor
    from freefall.cli import main
    raise SystemExit(main())
