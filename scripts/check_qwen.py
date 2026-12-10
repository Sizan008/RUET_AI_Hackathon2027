"""Run one actual Ollama fallback through the production compiler on this PC."""
import asyncio
import sys
from pathlib import Path
from time import monotonic

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from night_watch.compiler import Compiler, CompilationFailed
from night_watch.english import Unsupported, dissect, parse_condition
from night_watch.rule_tree import references, matches


async def check():
    load_dotenv(ROOT / ".env")
    text = ("If the amount of this payment is at least 7000 Taka, hold it as mule activity "
            "and keep checking the rest.")
    words, literals, _, _ = dissect(text)
    try:
        parse_condition(words, literals)
    except Unsupported:
        pass
    else:
        raise SystemExit("This probe now uses the deterministic parser. Choose a different paraphrase.")
    compiler = Compiler()
    began = monotonic()
    try:
        rules = await compiler.ruleset({"rules":[{"id":"probe","enabled":True,"priority":1,"text":text}]}, 7.5)
    except CompilationFailed:
        raise SystemExit("FAIL: fallback unavailable, invalid or timed out. Check Ollama, model tag and deadline.") from None
    tree = rules[0]["when"]
    print(f"Fallback took {monotonic()-began:.3f}s. Condition: {tree}")
    if set(references(tree)) != {"event.amount"} or any(
            matches(tree, {"event.amount":n}) != (n >= 7000) for n in (6999,7000,7001)):
        raise SystemExit("FAIL: model translation did not preserve the amount boundary.")
    print("PASS: real model fallback and 7000 boundary")


if __name__ == "__main__":
    asyncio.run(check())
