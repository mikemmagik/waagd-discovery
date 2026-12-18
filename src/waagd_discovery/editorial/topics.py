"""Conservative prefilter: never let a speculative headline override a current conflict."""

import re
import unicodedata

from waagd_discovery.editorial.trusted_publishers import sensitive_risks

_CURRENT = re.compile(
    r"\b(?:gaza|ukrain\w*|kyiv|israel\w*|palestin\w*|hamas|hezbollah|donbas\w*|"
    r"russia\w*|iran\w*|sudan\w*|yemen\w*|houthi\w*|ceasefires?|battlefields?|"
    r"air\s*strikes?|drone strikes?|missiles?|bombings?|shelling|hostages?|"
    r"invasion\w*|troops?|front\s*lines?|casualties|military|conflicts?|"
    r"attacks?|offensives?|soldiers?|artillery|fighters?|strikes?|combat|fighting)\b"
)
_WORLD = re.compile(r"\b(?:world war(?: (?:iii|3|three))?|ww\s*(?:iii|3))\b")
_SCENARIO = re.compile(r"\b(?:hypothetical|fictional|imagine|simulat\w*|what if|scenario\w*)\b")
_ENTERTAINMENT = re.compile(
    r"\b(?:films?|movies?|cinema|superheroes|superhero|trailers?|sequels?|box office|tv series)\b"
)
_TECH = re.compile(
    r"\b(?:ai|artificial intelligence|machine learning|algorithms?|robot\w*|automation|"
    r"automated|chatbots?|llms?|openai|chatgpt|tech|technolog\w*|software|hardware|"
    r"comput\w*|quantum|internet|smartphones?|microchips?|semiconductors?|"
    r"cyber\w+|androids?|self driving|deepfakes?|digital|data cent(?:er|re)s?)\b"
)
_DOOM = re.compile(
    r"\b(?:"
    r"doomsday|extinction|apocalyp\w*|existential (?:risk|threat)|armageddon|"
    r"end of (?:the world|humanity|civilization)|asteroid impact|civilization collapse)\b"
)


def eligible(title: str | None, description: str | None) -> bool:
    if not title or sensitive_risks(title, description):
        return False
    text = unicodedata.normalize("NFKC", title + " " + (description or "")).casefold()
    text = re.sub(r"[\W_]+", " ", text)
    if _CURRENT.search(text) or re.search(r"\b(?:wars?|warfare|wartime)\b", _WORLD.sub("", text)):
        return False
    if _WORLD.search(text):
        return bool(_SCENARIO.search(text))
    return bool(_TECH.search(text) or (_DOOM.search(text) and not _ENTERTAINMENT.search(text)))
