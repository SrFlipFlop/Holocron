"""Bounded explanation preferences shared by settings, generation and reading."""
DEFAULT = "fuller"
PROFILES = {
    "modest": ("Modest", "Aim for a detailed summary of 200–300 words and takeaways of 2 sentences each."),
    "fuller": ("Fuller", "Aim for a detailed summary of 300–500 words and takeaways of 2–4 sentences each."),
    "deep": ("Deep", "Aim for a detailed summary of 700–1000 words and expanded takeaways of 4–6 sentences each."),
}


def guidance(depth):
    label, target = PROFILES[depth]
    return (
        f"Requested explanation depth: {label}. {target} "
        "Keep the brief summary a quick overview, aiming for 60–100 words. "
        "Let the source determine the number of takeaways at every depth. Include each distinct, "
        "worthwhile idea supported by the retained material. Combine overlapping points, skip trivia, "
        "and return no takeaways if none are warranted. Depth guides how fully to explain each idea. "
        "Explain what each point means, why it matters, and a concrete implication or caveat where supported. "
        "Use readable paragraphs for the detailed summary. These are soft, source-proportionate targets, "
        "never minimum lengths: never pad or invent unsupported claims to meet them. "
        "Thin sources, abstracts and excerpts may be shorter; make their limited scope explicit. "
    )
