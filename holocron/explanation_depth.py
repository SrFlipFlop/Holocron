"""Bounded explanation preferences shared by settings, generation and reading."""
from dataclasses import dataclass
from typing import NamedTuple

DEFAULT = "fuller"
BRIEF_SUMMARY_WORDS = "60–100"
LEGACY_UNKNOWN_LABEL = "Unknown (legacy analysis)"


class DepthOption(NamedTuple):
    key: str
    label: str


@dataclass(frozen=True)
class _DepthProfile:
    key: str
    label: str
    detailed_summary_words: str
    takeaway_sentences: str
    settings_takeaways: str
    guidance_takeaways: str


_PROFILES = {
    profile.key: profile
    for profile in (
        _DepthProfile(
            key="modest",
            label="Modest",
            detailed_summary_words="200–300",
            takeaway_sentences="2",
            settings_takeaways="two-sentence takeaways",
            guidance_takeaways="takeaways of 2 sentences each",
        ),
        _DepthProfile(
            key="fuller",
            label="Fuller",
            detailed_summary_words="300–500",
            takeaway_sentences="2–4",
            settings_takeaways="takeaways of 2–4 sentences",
            guidance_takeaways="takeaways of 2–4 sentences each",
        ),
        _DepthProfile(
            key="deep",
            label="Deep",
            detailed_summary_words="700–1000",
            takeaway_sentences="4–6",
            settings_takeaways="expanded takeaways",
            guidance_takeaways="expanded takeaways of 4–6 sentences each",
        ),
    )
}


def options() -> tuple[DepthOption, ...]:
    return tuple(DepthOption(profile.key, profile.label) for profile in _PROFILES.values())


def is_valid(depth) -> bool:
    return isinstance(depth, str) and depth in _PROFILES


def normalize(depth) -> str:
    return depth if is_valid(depth) else DEFAULT


def reader_label(depth) -> str:
    return _PROFILES[depth].label if is_valid(depth) else LEGACY_UNKNOWN_LABEL


def settings_help() -> str:
    summaries = " ".join(
        f"{profile.label}{' (default)' if profile.key == DEFAULT else ''}: "
        f"{profile.detailed_summary_words} words and {profile.settings_takeaways}."
        for profile in _PROFILES.values()
    )
    return (
        f"{summaries} "
        "The source determines how many distinct takeaways are worth keeping. "
        "Depth controls how fully each is explained. "
        f"Brief summaries aim for {BRIEF_SUMMARY_WORDS} words. "
        "Soft targets depend on retained source material; thin sources may be shorter. "
        "Changes apply to future analyses; existing explanations stay as generated."
    )


def guidance(depth) -> str:
    profile = _PROFILES[depth]
    return (
        f"Requested explanation depth: {profile.label}. "
        f"Aim for a detailed summary of {profile.detailed_summary_words} words and {profile.guidance_takeaways}. "
        f"Keep the brief summary a quick overview, aiming for {BRIEF_SUMMARY_WORDS} words. "
        "Let the source determine the number of takeaways at every depth. Include each distinct, "
        "worthwhile idea supported by the retained material. Combine overlapping points, skip trivia, "
        "and return no takeaways if none are warranted. Depth guides how fully to explain each idea. "
        "Explain what each point means, why it matters, and a concrete implication or caveat where supported. "
        "Use readable paragraphs for the detailed summary. These are soft, source-proportionate targets, "
        "never minimum lengths: never pad or invent unsupported claims to meet them. "
        "Thin sources, abstracts and excerpts may be shorter; make their limited scope explicit. "
    )
