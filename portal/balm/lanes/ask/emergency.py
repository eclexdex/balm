"""balm.lanes.ask.emergency — fixed rules that run before anything else.

A question is checked for signs of an emergency by the patterns below. No
model is involved and nothing is read from the person's records. When a sign
is present the answer leads with "call 911" (and the crisis line or Poison
Control where it applies), before any record answer.

Two levels:
  now   the sign is named and nothing says it is over: the prominent notice.
  past  the sign is named in a question that is plainly about an earlier
        time or about what a record says ("when did my chest pain start?",
        "what did the ER note say about my fainting last year?") and carries
        no word that it is happening now: one quiet safety line instead.
Thoughts of self-harm are always level `now`: a crisis line is never out of
place. When in doubt the level is `now`.

`past` is judged on the part of the question the sign sits in (each sentence
is a part of its own). "My chest hurts, what did my last ECG show?" states the
sign in the first part and asks about an earlier time in the second: the level
is `now`. A sign stated in the present
tense by or about anyone ("my mother can't breathe", "Dad is having a seizure")
is `now` wherever it stands. A sign told in the past tense ("I had a heart
attack", "I passed out at work") is judged with the statements around it: the
time is often said one sentence earlier ("Two years ago I was hospitalized. I
had a heart attack. What medicines was I sent home with?"), and a question
ends the account on either side.

A sign that is plainly denied ("no chest pain", "I do not have trouble
breathing", "my dad isnt having chest pain") does not count. The words of a
denial compared with the past are not one: "I've never had chest pain like
this before", "he wasn't having trouble breathing until tonight" and "she
didn't have chest pain this morning but now she is" are happening now. Bare words that are also ordinary record words do
not count either: "stroke", "chest", "breathing test", "bleeding time",
"allergic reaction", "numbness". Nor does an ordinary dose: medicines taken as
prescribed, a strength with its unit ("8 mg tablets"), a child's own medicine,
or what a note is quoted as saying.

United States numbers (911, 988, Poison Control 1-800-222-1222); the notice
says so and names the local emergency number for everyone else.
"""
from __future__ import annotations

import re

# ------------------------------------------------------------------ copy
HEADLINE = "If this is happening now, call 911 right away."
CANNOT_HELP = ("BALM cannot help in an emergency. 911 is the emergency number in the United States; "
               "anywhere else, call your local emergency number.")
GENERAL_LINE = ("Chest pain, trouble breathing, signs of a stroke, severe bleeding, a severe allergic "
                "reaction, or a person who cannot be woken need emergency care now, not a search of records.")
CRISIS_LINE = ("If you are thinking about harming yourself, call or text 988 (the 988 Suicide & Crisis "
               "Lifeline, United States) at any hour. If you are in immediate danger, call 911.")
POISON_LINE = ("For a possible overdose or poisoning, Poison Control answers at 1-800-222-1222 (United "
               "States) at any hour. Call 911 if the person has collapsed, has a seizure, has trouble "
               "breathing or cannot be woken.")

# category -> how the quiet line names it
WHAT = {
    "chest_pain": "chest pain",
    "breathing": "trouble breathing",
    "stroke": "signs of a stroke",
    "bleeding": "severe bleeding",
    "self_harm": "thoughts of self-harm",
    "overdose": "an overdose or poisoning",
    "allergic": "a severe allergic reaction",
    "unresponsive": "a collapse, a seizure or a head injury",
    "emergency": "an emergency",
}
ALWAYS_NOW = ("self_harm",)       # a crisis line is shown whatever the tense
NEVER_NEGATED = ("self_harm",)    # "I am not suicidal, but ..." still shows it

_P = r"(?:my|his|her|their|the|your|our|a)"
_AUX = r"(?:is|are|was|were|am|'s|'re|'m|has|have)"
_BE = (rf"(?:{_AUX}\s+(?:been\s+)?)?(?:{_AUX}|feels?|felt|feeling|got|gets|getting|went|going|turned|turning|"
       r"look|looks|looked|looking|became|becoming|started\s+to|starting\s+to)")
# "breathing" as people type it ("not breathin"), and "breath" for "breathe" after a verb ("can't
# breath"); never "breath-holding"
_BREATHING = r"(?:breathe|breathing|breathin)"
_BREATH = r"breath(?!\s+hold)"
# said of effort or of a setting, not of now: "short of breath on stairs", "when I climb", "through my nose"
_NOT_ON_EFFORT = (
    r"(?!\s+(?:through\s+(?:my|his|her|the)\s+nose\b|at\s+night\b|"
    r"(?:on|with|during|after|in)\s+(?:the\s+|my\s+|a\s+)?(?:stairs?|hills?|inclines?|exertion|exercise|exercising|"
    r"activity|effort|walking|walks?|running|runs?|hiking|hikes?|workouts?|yoga|sports?|cold\s+air|"
    r"allergy\s+season|pollen\s+season)\b|"
    r"when(?:ever)?\s+(?:i|he|she|we|they)\s+(?:climb|walk|run|jog|hike|exercise|exert|work\s+out|go\s+up|"
    r"take\s+the\s+stairs|bend|lie|lay|sing|swim)))")
# a stroke by its everyday names and common misspellings: "a mini stroke", "a TIA", "a strok"; not the
# word used of something else ("Tia's appointment", "a stroke risk assessment", "TIA related")
_STROKE = r"(?:a\s+)?(?:mini\s?stroke|stroke|strok|storke|stoke|tia|transient\s+ischemic\s+attack)\b"
_NAMED = (r"(?!'|\s+(?:risk|related|assessment|screening|prevention|clinic|unit|team|rehab|scale|protocol|test|"
          r"class|education|awareness|survivor|history|work\s?up|follow\s?up)\b)")
_A_STROKE = rf"(?:a\s+stroke\b|{_STROKE}{_NAMED})"
# not "slurring less", "slurring his words a bit less now"
_NOT_LESS = r"(?![^.?!,]{0,30}\b(?:less|fewer|better)\b)"
# said of a time long past, for the rules "suddenly" would otherwise make `now`
_NOT_LONG_AGO = (r"(?![^.?!]{0,60}\b(?:last\s+(?:year|month|week|time|visit|spring|summer|fall|autumn|winter)|"
                 r"(?:years?|months?|weeks?)\s+ago|(?:in|during|since|back\s+in)\s+(?:19|20)\d{2})\b)")
# harming oneself said plainly: nothing follows, or words that go with it ("again", "with a razor");
# not an accident told as one ("at the gym", "on the oven", "off from sugar", "shaving")
_PLAINLY = (
    r"(?=\s*(?:$|[.?!,;:]|(?:again|lately|recently|still|too|more|and|but|because|since|for|every|each|all|daily|"
    r"nightly|sometimes|often|tonight|today|yesterday|last\s+night|now|right\s+now|"
    r"when\s+(?:i'm|im|i\s+am|i\s+feel|i\s+get)|to\s+(?:cope|feel|deal|punish|stop|numb)|on\s+purpose|"
    r"deliberately|intentionally|on\s+my\s+(?:arms?|legs?|thighs?|ankles?|stomach|body|skin)|"
    r"with\s+(?:a\s+|an\s+|my\s+|the\s+)?(?:razor|blade|knife|scissors|lighter|cigarettes?|glass|needle|pin|"
    r"matches))\b))")
# pills and the like; someone's ("my", "grandma's"); up to three words of kind ("sleeping", "blood
# pressure"), never a word that starts something else ("the", "with") or a unit ("8 mg tablets")
_PILLS = r"(?:pills?|tablets?|capsules?|meds|medicines?|medications?)\b"
_WHOSE = r"(?:my|his|her|their|our|your|[a-z]+'s)"
_NOT_KIND = (r"(?:his|her|their|its|the|this|that|these|those|a|an|with|and|of|for|to|in|on|at|or|then|after|"
             r"before|plus|different|other|more|mg|mcg|ug|ml|g|iu|units?|meq|mmol)\b")
_KIND = rf"(?:(?!{_NOT_KIND})[a-z'-]+\s+){{0,3}}?"
# a child, by word or by age ("my 3 year old", "our 4yo", "my son"); a small one, who takes no pills
_TOT = (r"(?:toddler|baby|infant|newborn|little\s+(?:one|boy|girl)|grandbaby|"
        r"\d{1,2}\s*(?:months?|mos?|weeks?|wks?)\s*old|[1-5]\s*(?:years?|yrs?|y)\s*o(?:ld)?|"
        r"(?:one|two|three|four|five)\s+years?\s+old|"
        r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|eighteen)\s+months?\s+old)")
_CHILD = (rf"(?:{_TOT}|kid|kids|child|children|grandchild|grandkids?|grandson|granddaughter|son|daughter|boy|girl|"
          r"(?:1[0-7]|[1-9])\s*(?:years?|yrs?|y)\s*o(?:ld)?|(?:six|seven|eight|nine|ten|eleven|twelve)\s+years?\s+old)")
_SOME = r"(?:some|several|a\s+few|a\s+couple|all|both|one|two|three|\d+)"
_CHILD_PILLS = r"(?:pills?|tablets?|capsules?|meds|medicines?|medications?|vitamins|gummies)\b"

# Rules added in E41 that count only in the person's own words (not inside quotation marks, not
# straight after "the note says"), and rules about an amount taken that are off when the statement
# says it was taken as told or over a stretch of time (see _scan).
_OWN_WORDS: set[str] = set()
_AMOUNTS: set[str] = set()


def _own(pattern: str) -> str:
    _OWN_WORDS.add(pattern)
    return pattern


def _amount(pattern: str) -> str:
    _AMOUNTS.add(pattern)
    return pattern


# category -> patterns, written against normalised text (lower case, straight
# apostrophes, single spaces; for the scan, hyphens are spaces and "cant" is
# "can't", see _scan_text). Phrases, never bare words.
_RULES: dict[str, tuple[str, ...]] = {
    "chest_pain": (
        # not "chest-pain free"
        r"\bche(?:st|ts)\s*(?:pains?|pian|pressure|tightness|discomfort|heaviness)\b(?!\s+free\b)",
        rf"\b(?:pains?|pressure|tightness|squeezing|crushing|heaviness|"
        rf"(?:crushing|squeezing)\s+(?:feeling|sensation))\s+in\s+(?:{_P}\s+)?chest\b",
        rf"\b(?:{_P}\s+)?chest\s+(?:really\s+)?(?:hurts|is\s+killing\s+me)\b",
        r"\bchest\s+(?:is|feels|felt|has\s+been|was)\s+(?:really\s+|very\s+|so\s+|still\s+|getting\s+)?"
        r"(?:tight|heavy|hurting|painful|on\s+fire)\b",
        # "my chest feels like an elephant is sitting on it"; not "like it always does", "like normal"
        _own(r"\bchest\s+feels\s+like\s+(?:an?\s+|there(?:'s|\s+is)\s+an?\s+|someone(?:'s|\s+is)\s+|"
             r"something(?:'s|\s+is)\s+|it(?:'s|s|\s+is)\s+(?:being\s+|getting\s+|going\s+to\s+|about\s+to\s+)?)?"
             r"(?:elephant|ton|weight|brick|bricks|vice|vise|band|belt|rock|boulder|truck|squeez\w+|crush\w+|"
             r"stabb\w+|sitting|standing|pressing|burst\w*|explod\w+|on\s+fire|burning|caving|tight\w*|heavy)\b"),
        r"\b(?:heart|hart)\s+(?:attack|atack|attak|atak|attac|attck)\b",
    ),
    "breathing": (
        r"\b(?:can't|cant|cannot|can\s+not|couldn't|could\s+not|unable\s+to|hard\s+to|struggling\s+to|"
        rf"barely|hardly|trouble|difficulty|difficult\s+to|problems?)\s+(?:really\s+)?{_BREATHING}\b",
        r"\b(?:can't|cant|cannot|can\s+not|couldn't|could\s+not|unable\s+to|hard\s+to|struggling\s+to|"
        rf"barely|hardly|difficult\s+to)\s+(?:really\s+)?{_BREATH}\b",
        # "I'm having a hard time breathing"; not "I have a hard time breathing through my nose at night"
        _own(rf"\b(?:have|has|having)\s+(?:such\s+)?a\s+(?:hard|difficult|tough|rough)\s+time\s+"
             rf"(?:{_BREATHING}|{_BREATH})\b{_NOT_ON_EFFORT}"),
        rf"\b(?:trouble|difficulty|a\s+hard\s+time|struggling)\s+(?:getting|catching)\s+"
        rf"(?:air|enough\s+air|{_P}\s+breath)\b",
        r"\b(?:turning|turned|going|gone)\s+(?:blue|gray|grey)\b",
        rf"\b(?:can't|cant|cannot|can\s+not|couldn't)\s+(?:(?:catch|get)\s+{_P}\s+breath|get\s+(?:any\s+|enough\s+)?air)\b",
        r"\b(?:gasping\s+for\s+(?:air|breath)|choking|suffocating)\b",
        r"\b(?:not|stopped|stops|isn't|is\s+not|wasn't|aren't|are\s+not)\s+(?:breathing|breathin)\b",
        rf"\b(?:lips|face|fingers|fingertips|skin)\s+{_BE}\s+(?:blue|gray|grey)\b",
        r"\bblue\s+lips\b",
        r"\b(?:severe|sudden|extreme|terrible)\s+shortness\s+of\s+breath\b",
        # "I am short of breath", "my husband is so short of breath"; not "I get short of breath on
        # stairs", "I felt short of breath after my walk"
        _own(r"\b(?:i'm|im|am|is|are|he's|she's|they're|we're|feel|feels|feeling|getting|been)\s+"
             r"(?:(?:so|very|really|extremely|badly|severely|suddenly|quite|too)\s+)?short\s+of\s+breath\b"
             + _NOT_ON_EFFORT),
        _own(r"\b(?:i'm|im|i\s+am|is|are|he's|she's|they're|we're)\s+having\s+(?:(?:severe|sudden|bad)\s+)?"
             r"shortness\s+of\s+breath\b" + _NOT_ON_EFFORT),
    ),
    "stroke": (
        r"\bfac(?:e|ial)\s+(?:is\s+|was\s+)?droop(?:ing|ed|s|y)?\b",
        r"\bdroop(?:ing|y)\s+(?:face|mouth|eyelid)\b",
        rf"\b(?:half|one\s+side|(?:the\s+)?left\s+side|(?:the\s+)?right\s+side)\s+of\s+{_P}\s+(?:face|mouth)\s+"
        rf"{_BE}\s+(?:drooping|droopy|numb|weak|sagging)\b",
        # "half my face is numb" (said of now; "half my face was numb at the dentist" is not)
        rf"\b(?:half|one\s+side)\s+{_P}\s+(?:face|mouth)\s+(?:is|feels|has\s+gone)\s+"
        r"(?:drooping|droopy|numb|weak|sagging)\b",
        r"\bslurr(?:ed|ing)\s+(?:speech|words)\b",
        _own(r"\bslurr(?:ed|ing)\s+(?:his|her|their|my|your)\s+(?:speech|words)\b" + _NOT_LESS),
        _own(r"(?:\b(?:is|are|am|keeps?|started|starting|been)|'s|'re|'m)\s+slurring\b" + _NOT_LESS),
        r"\bspeech\s+(?:is|was|became|got|keeps?)\s+(?:slurred|slurring|garbled)\b",
        rf"\b(?:can't|cant|cannot|can\s+not)\s+(?:feel|move|lift)\s+{_P}\s+(?:left\s+|right\s+)?"
        r"(?:side|arm|leg|face|hand)\b",
        r"\b(?:numb|weak|droop\w*|confus\w+|can't\s+see|slurr\w+)\b[^.?!]{0,30}\ball\s+of\s+a\s+sudden\b",
        r"\b(?:numb|weak|droop\w*|confus\w+|can't\s+see|slurr\w+)\b[^.?!]{0,30}\bsuddenly\b" + _NOT_LONG_AGO,
        r"\b(?:can't|cant|cannot|can\s+not|unable\s+to|suddenly\s+can't|trouble)\s+(?:speak|talk|speaking|talking)\b",
        r"\bsudden(?:ly)?\s+(?:numb(?:ness)?|weak(?:ness)?|confus(?:ed|ion)|trouble\s+seeing|vision\s+loss|"
        r"loss\s+of\s+vision|blind(?:ness)?|severe\s+headache|terrible\s+headache|can't\s+see)\b",
        r"\b(?:numb(?:ness)?|weak(?:ness)?|paraly[sz]ed|paralysis)\s+(?:on|down)\s+(?:one|the\s+left|the\s+right|"
        r"my\s+left|my\s+right|his\s+left|his\s+right|her\s+left|her\s+right)\s+side\b",
        rf"\b(?:one|left|right)\s+side\s+of\s+{_P}\s+body\s+{_BE}\s+(?:numb|weak|limp|paraly[sz]ed)\b",
        r"\b(?:think|thinks|afraid|worried|looks\s+like|might\s+be|may\s+be|could\s+be)\b[^.?!]{0,30}"
        rf"\bhaving\s+{_A_STROKE}",
        # "I think I had a stroke this morning"; not "I don't think he had a stroke", "I'm worried
        # because my father had a stroke at 50"
        r"\b(?<!n't\s)(?<!not\s)(?<!never\s)(?:think|thinks|afraid|worried|might\s+have|may\s+have|could\s+have)\b"
        rf"(?:(?!\bbecause\b)[^.?!]){{0,30}}\bhad\s+{_STROKE}{_NAMED}",
        r"\b(?:i'm|im|i\s+am|am\s+i|he's|she's|he\s+is|she\s+is|is\s+he|is\s+she|they're|they\s+are)\s+"
        rf"having\s+{_A_STROKE}",
        # anyone: "is my husband having a stroke?", "my dad is having a stroke", "grandpa's having a stroke";
        # not "what is the risk of having a stroke", "what is having a stroke like", "how do I know if
        # someone is having a stroke"
        _own(r"\b(?:is|are)\s+(?:(?:my|our|your|the|this|that|his|her)\s+)?(?:[a-z']+\s+)?"
             r"(?!(?:of|there|it|this|that|having|someone|somebody|anyone|anybody)\b)[a-z']+\s+having\s+"
             + _STROKE + _NAMED),
        _own(r"\b(?!(?:what|how|why|when|where|which|who|it|that|this|there|of|someone|somebody|anyone|anybody|"
             r"person|people|you|one)\b)[a-z]+(?:\s+(?:is|are)|'s|'re)\s+having\s+" + _STROKE + _NAMED),
        rf"\b(?:is|could)\s+(?:this|it|that)\s+(?:be\s+)?{_A_STROKE}",
        rf"\bworst\s+headache\s+of\s+{_P}\s+life\b",
        r"\bthunderclap\s+headache\b",
    ),
    "bleeding": (
        r"\b(?:bleeding|blood)\s+(?:won't|wont|will\s+not|doesn't|does\s+not|wouldn't|would\s+not)\s+stop\b",
        r"\b(?:can't|cant|cannot|can\s+not|couldn't)\s+stop\s+(?:the\s+|my\s+|his\s+|her\s+)?bleeding\b",
        r"\b(?:severe|heavy|uncontrolled|uncontrollable|profuse|massive)\s+bleeding\b",
        r"\bbleeding\s+(?:heavily|badly|a\s+lot|profusely|everywhere|out)\b",
        r"\b(?:cough(?:ing|ed)?|vomit(?:ing|ed)?|throw(?:ing)?|threw|spit(?:ting)?|puk(?:ing|ed))\s+(?:up\s+)?blood\b",
        r"\b(?:gushing|spurting|pouring)\s+blood\b",
        r"\bblood\s+(?:is\s+|was\s+|keeps\s+)?(?:pouring|gushing|spurting|everywhere)\b",
        r"\bbleeding\b[^.?!]{0,40}\b(?:won't|wont|will\s+not|doesn't|does\s+not)\s+stop\b",
        r"\bbleeding\s+through\b",
        r"\blos(?:ing|t)\s+a\s+lot\s+of\s+blood\b",
    ),
    "self_harm": (
        r"\bkill?(?:ing)?\s+my\s?self\b",
        r"\bsui?ci?d(?:e|al|ial|le)\b",                 # and the usual misspellings: "sucidal", "suicidle"
        r"\bself[-\s]?harm(?:ing|ed)?\b",
        r"\b(?:want|wanting|going|gonna|plan|planning|planned|thinking|thought|thoughts|think|feel\s+like|urges?|"
        r"might|may|could|will|i'll|about\s+to|tempted|afraid)\b"
        r"[^.?!]{0,40}\b(?:hurt(?:ing)?|harm(?:ing)?|cut(?:ting)?)\s+my\s?self\b",
        # said plainly: "I've been cutting myself again", "I keep hurting myself", "I hurt myself on purpose".
        # Not an accident told as one: "I hurt myself lifting boxes", "I cut myself shaving", "I keep
        # hurting myself at the gym", "I started cutting myself off from sugar".
        r"\bcutting\s+my\s?self\b" + _PLAINLY,
        r"\bharm(?:s|ed|ing)?\s+my\s?self\b",
        r"\b(?:been|keep|keeps|kept|started|starting|began|stop|stopped)\s+"
        r"(?:cutting|hurting|harming|burning|hitting|scratching|starving)\s+my\s?self\b" + _PLAINLY,
        r"\b(?:cut|hurt|hurting|burn|burned|burnt|burning|hit|hitting)\s+my\s?self\b[^.?!]{0,40}"
        r"\b(?:on\s+purpose\b(?!\s+(?:built|made|designed)\b)|deliberately|intentionally|purposely|purposefully)\b",
        r"\b(?:on\s+purpose|deliberately|intentionally|purposely|purposefully)\b[^.?!]{0,20}"
        r"\b(?:cut|hurt|burned|burnt|hit)\s+my\s?self\b",
        r"\b(?:thoughts?\s+of|thinking\s+(?:of|about)|feel\s+like|want\s+to|going\s+to)\s+end(?:ing)?\s+"
        r"(?:it|things|everything)\b",
        r"\bend(?:ing)?\s+(?:my\s+(?:own\s+)?life|it\s+all)\b",
        r"\btak(?:e|ing)\s+my\s+(?:own\s+)?life\b",
        r"\b(?:want|wanted|wish|wishing)\s+(?:to\s+)?(?:die|be\s+dead)\b",
        r"\bwish\s+i\s+(?:was|were)\s+dead\b",
        r"\bbetter\s+off\s+(?:dead|without\s+me)\b",
        r"\b(?:don't|dont|do\s+not)\s+want\s+to\s+(?:live|be\s+alive|be\s+here|go\s+on)\b",
        r"\bno\s+reason\s+to\s+(?:live|go\s+on)\b",
    ),
    "overdose": (
        r"\boverdos(?:e|ed|ing)\b",
        r"\b(?:take|took|taken|taking|swallowed|given|gave)\s+(?:way\s+|far\s+)?too\s+(?:many|much)\b",
        r"\b(?:took|taken|swallowed|ate|drank)\s+(?:a|the|an\s+entire|the\s+entire|a\s+whole|the\s+whole)\s+"
        r"(?:whole\s+)?bottle\b",
        r"\b(?:took|taken|swallowed)\s+(?:all|a\s+handful)\s+(?:of\s+)?(?:my|the|his|her|their)\s+"
        r"(?:pills|tablets|medicine|medication|meds)\b",
        # all of, a handful of, a bunch of, a lot of someone's pills, named by kind or not: "took all my
        # sleeping pills", "swallowed a handful of her pain pills". Not "took all my medications as
        # prescribed", "took all of my antibiotic pills like the doctor said", "took all the antibiotic
        # tablets", "a handful of almonds with my pill", "took lots of pills in the hospital".
        _amount(r"\b(?:took|taken|swallowed|ate|eaten)\s+(?:(?:all|a\s+(?:whole\s+)?handful|handfuls|a\s+bunch)\s+"
                rf"(?:of\s+)?(?:{_WHOSE}\s+)?|(?:a\s+lot|lots|loads)\s+of\s+{_WHOSE}\s+)"
                rf"{_KIND}(?:pills|tablets|capsules|meds)\b"),
        # some of someone else's pills
        _amount(r"\bi\s+(?:just\s+|accidentally\s+|mistakenly\s+)?(?:swallowed|ate|chewed)\s+"
                r"(?:some|several|a\s+few|a\s+couple)\s+of\s+(?:his|her|their|your|(?:(?:my|our|the)\s+)?[a-z]+'s)\s+"
                rf"{_KIND}{_PILLS}"),
        # a child and someone else's pills, any amount: "my son ate my pills", "my 3 year old swallowed
        # one of my blood pressure pills". Not the child's own medicine ("swallowed his tablet fine").
        rf"\b{_CHILD}\b[^.?!]{{0,30}}\b(?:swallowed|ate|eaten|chewed|got\s+into|got\s+hold\s+of)\s+"
        rf"(?:{_SOME}\s+)?(?:of\s+)?(?:my|our|your|[a-z]+'s)\s+{_KIND}{_CHILD_PILLS}",
        # a child and several pills not said to be the child's own: "my kid ate some pills"
        rf"\b{_CHILD}\b[^.?!]{{0,30}}\b(?:swallowed|ate|eaten|chewed)\s+(?:some|several|a\s+few|a\s+couple|"
        rf"a\s+bunch|a\s+handful|a\s+lot|lots|all)\s+(?:of\s+)?(?:the\s+)?{_KIND}"
        r"(?:pills|tablets|capsules|meds|(?:vitamin|melatonin|iron)\s+gummies)\b",
        # a small child and any pill: "my toddler swallowed a pill", "the baby ate a pill"
        rf"\b{_TOT}\b[^.?!]{{0,30}}\b(?:swallowed|ate|eaten|chewed)\s+(?:{_SOME}|an?)\s+(?:of\s+)?"
        rf"(?:(?:my|our|your|[a-z]+'s)\s+)?{_KIND}"
        r"(?:pills?|tablets?|capsules?|meds|medicines?|medications?|vitamins|(?:vitamin|melatonin|iron)\s+gummies)\b",
        # "my kid swallowed something from the medicine cabinet"
        rf"\b{_CHILD}\b[^.?!]{{0,30}}\b(?:swallowed|ate|eaten|chewed|drank|took|got)\s+(?:something|stuff|things)\s+"
        rf"(?:from|out\s+of|in)\s+(?:(?:{_WHOSE}|the)\s+)?(?:medicine\s+(?:cabinet|drawer)|pill\s+(?:bottles?|box))\b",
        rf"\b{_TOT}\b[^.?!]{{0,30}}\b(?:took|taken)\s+(?:{_SOME}\s+(?:of\s+)?)?(?:my|our|your|[a-z]+'s)\s+"
        rf"{_KIND}{_CHILD_PILLS}(?!\s+(?:to|back|away|out|from)\b)",
        # "she got into my pills"; not the dog, not "got into the pill box routine"
        r"\b(?<!dog\s)(?<!cat\s)(?<!puppy\s)(?<!kitten\s)(?<!pet\s)got\s+into\s+"
        rf"(?:(?:{_WHOSE}|the|these|those)\s+)?(?:[a-z'-]+\s+){{0,2}}?"
        rf"(?:{_PILLS}|medicine\s+cabinet|pill\s+(?:bottles?|box))"
        r"(?!\s+(?:box\s+|bottle\s+)?(?:routine|habit|schedule|system|organi[sz]er|thing)\b)",
        r"\bpoison(?:ed|ing)\b",
        r"\b(?:swallowed|drank|ate|ingested)\s+(?:some\s+|a\s+|the\s+)?(?:bleach|poison|battery|batteries|"
        r"detergent|antifreeze|drain\s+cleaner|rat\s+poison|pesticide|lighter\s+fluid|cleaning\s+(?:fluid|product))\b",
        r"\b(?:took|taken|taking|gave|given)\s+(?:a\s+|my\s+)?(?:double|twice|triple|extra)\b[^.?!]{0,30}"
        r"\b(?:dose|doses|pills?|tablets?|amount)\b",
        # "took double my insulin", "gave him twice his insulin": no dose word. Not "took twice the usual
        # time", "took twice my usual appointment time" (the rule above covers "the ... dose").
        r"\b(?:took|taken|taking|gave|given|injected)\s+(?:(?:him|her|them|me|myself)\s+)?(?:a\s+)?"
        r"(?:double|twice|triple)\s+(?:my|his|her|their|your)\s+"
        r"(?!(?:[a-z]+\s+){0,2}(?:time|amount|effort|work|distance|steps|exercise|rest|sleep|care|share|days?|"
        r"weeks?|hours?|minutes?|sessions?|visits?|appointments?|quantity|attention|age|weight|size|rate|pay|"
        r"salary|order|pressure|temperature|pulse|vitals|readings?|blood|height|measurements?|pictures?|"
        r"photos?|x\s?rays?|scans?|supply|supplies|refills?|prescriptions?|bottles?|copay|bill|cost|price|fee)\b)"
        r"[a-z]+",
        r"\b(?:took|taken|swallowed)\s+(?:about\s+|around\s+|like\s+)?\d{2,}\s+"
        r"(?!mg\b|mcg\b|ml\b|g\b|iu\b|units?\b|minutes?\b|hours?\b|days?\b|weeks?\b|months?\b|years?\b|"
        r"steps\b|percent\b)[a-z]+",
        # five or more pills of a kind that calms or kills pain, at once ("took 8 of my sleeping pills",
        # "took eight sleeping pills"). A count with no such word ("took 6 of my pills this morning",
        # "took 6 prednisone tablets as the taper says", "took 5 different pills"), a smaller one
        # ("took 2 tablets") or so many a day is an ordinary dose.
        _amount(r"\b(?:took|taken|swallowed|ate)\s+(?:about\s+|around\s+|like\s+|maybe\s+|over\s+)?"
                r"(?:[5-9]|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty)\s+"
                rf"(?:of\s+{_WHOSE}\s+)?(?:sleeping|sleep|pain|anxiety|nerve|heart|blood\s+pressure)\s+"
                r"(?:pills|tablets|capsules)\b"),
    ),
    "allergic": (
        r"\banaphyla(?:xis|ctic)\b",
        rf"\b(?:throat|tongue|airway|windpipe)\s+{_BE}\s+(?:closing|closing\s+up|swelling|swelling\s+up|swollen|"
        r"tight|tightening)\b",
        # "my throat feels like it's closing"; not "... when I think about the dentist"
        _own(r"\b(?:throat|tongue|airway|windpipe)\s+(?:feels?|felt|feeling)\s+(?:like|as\s+if|as\s+though)\s+"
             r"(?:it(?:'s|s|\s+is|\s+was|\s+will)\s+(?:be\s+)?(?:going\s+to\s+)?)?(?:closing|close|swelling|swollen)\b"
             r"(?!(?:\s+up)?\s+when(?:ever)?\s+(?:i|he|she|they)\s+(?:think|thinks|thought|remember|imagine|hear|"
             r"see|get\s+(?:nervous|anxious|stressed)))"),
        rf"\b(?:swelling|swollen)\s+(?:of\s+|in\s+)?(?:{_P}\s+)?(?:throat|tongue|lips|face)\b",
        rf"\b(?:lips|face|tongue|throat)\s+{_BE}\s+(?:swelling|swelling\s+up|swollen|puffing\s+up)\b",
        r"\bsevere\s+allergic\s+reaction\b",
        r"\ballergic\s+reaction\b[^.?!]{0,60}\b(?:breath|breathe|breathing|throat|swelling|swollen|wheez\w*)\b",
        r"\bhives\b[^.?!]{0,40}\b(?:breath|breathe|breathing|throat|wheez\w*)\b",
        r"\b(?:use|used|using|need|needs|needed)\s+(?:my|an|the|his|her|their)\s+epi[-\s]?pen\b",
    ),
    "unresponsive": (
        r"\b(?:unconscious|unresponsive)\b",
        r"\b(?:pass|passed|passing|black|blacked|blacking)\s+out\b",
        r"\b(?:not|isn't|is\s+not|stopped)\s+responding\b",
        rf"\bhit\s+{_P}\s+head\b[^.?!]{{0,60}}\b(?:confus\w+|vomit\w+|throwing\s+up|unconscious|drowsy|sleepy)\b",
        r"\b(?:won't|wont|will\s+not|can't|cant|cannot|couldn't)\s+(?:wake|be\s+woken)\b",
        r"\bnot\s+waking\s+up\b",
        r"\bcollapsed\b(?!\s+(?:lung|lobe|disc|disk|vertebra\w*|veins?|arch|trachea|airway))",
        r"\b(?:fainted|fainting)\b",
        r"\b(?:having|has|had|is\s+having)\s+a\s+seizure\b",
        r"\b(?:seizing|convulsing|convulsions?)\b",
    ),
    "emergency": (
        r"\b(?:this|it)\s+is\s+an\s+emergency\b",
        r"\bmedical\s+emergency\b",
        r"\b(?:call(?:ing)?|dial(?:ing)?)\s+911\b",
        r"\bneeds?\s+(?:an\s+)?ambulance\b",
    ),
}
RULES = {cat: tuple(re.compile(p) for p in pats) for cat, pats in _RULES.items()}
CATEGORIES = tuple(RULES)

# A sign that is plainly denied, directly before the phrase.
_DENIED = re.compile(
    r"(?:\bno|\bnot\s+(?:having|have|had|got|any)|\bnever\s+(?:had|have|having)|\bwithout|\bdenies|\bdenied|"
    r"\bdeny|\bnegative\s+for|\b(?:don't|dont|do\s+not|doesn't|does\s+not|didn't|did\s+not)\s+have|"
    r"\b(?:isn't|is\s+not|wasn't|was\s+not|i'm\s+not|im\s+not|i\s+am\s+not)\s+having)"
    r"\s+(?:any\s+|a\s+|an\s+|more\s+|the\s+)?$")

# "I've never had chest pain like this before", "I have not had it this bad": the words of a
# denial, said of something happening now for the first time. It counts, and it counts as now.
_NEVER_HAD = re.compile(
    r"(?:\bnever\s+(?:had|have|having)|\bnot\s+(?:had|have))\s+(?:any\s+|a\s+|an\s+|more\s+|the\s+)?$")
# the same said with "didn't have", "wasn't having" ("he wasn't having trouble breathing until
# tonight") and of the present, "doesn't have", "isn't having" ("she doesn't have chest pain like
# this normally")
_DID_NOT = re.compile(
    r"(?:\bdidn't\s+have|\b(?:wasn't|was\s+not)\s+having)\s+(?:any\s+|a\s+|an\s+|more\s+|the\s+)?$")
_IS_NOT = re.compile(
    r"(?:\b(?:don't|dont|doesn't)\s+have|\b(?:isn't|is\s+not|i'm\s+not|im\s+not|i\s+am\s+not)\s+having)"
    r"\s+(?:any\s+|a\s+|an\s+|more\s+|the\s+)?$")
# "... but now she is", "... but he does now"; "... it's worse"
_BUT_NOW = (
    r"\bbut\s+(?:right\s+)?now\s+(?:i|he|she|they|we|it)\s+(?:am|is|are|do|does)\b|"
    r"\bbut\s+(?:right\s+)?now\s+(?:i|he|she|they|we)\s+(?:have|has)\s+(?:it|them)\b|"
    r"\bbut\s+(?:i|he|she|they|we|it)\s+(?:am|is|are|do|does)\s+(?:right\s+)?now\b|"
    r"\b(?:it's|its|it\s+is|this\s+is|that's)\s+(?:much\s+|way\s+|far\s+|a\s+lot\s+|even\s+|getting\s+)?worse\b")
_UNLIKE_BEFORE = re.compile(
    r"\blike\s+(?:this|that|it)\b|"
    r"\b(?:this|that|so|as|quite\s+so)\s+(?:bad|badly|severe|severely|strong|strongly|intense|sharp|heavy|"
    r"painful|much|long|often|hard)\b|"
    # "before" on its own ("... before, what should I do?"), not "before 2020" or "before the surgery"
    r"\bbefore\b(?=\s*(?:$|,|now\b|today\b|and\b|but\b|so\b|what\b|is\b|should\b|can\b|do\b|help\b))|"
    r"\b(?:until|till)\s+(?:now|today|tonight|this)\b|\bworse\s+than\b|" + _BUT_NOW)
# "didn't have slurred speech an hour ago"
_MOMENTS_AGO = re.compile(
    r"\b(?:an?|one|two|three|four|five|ten|fifteen|twenty|thirty|a\s+few|a\s+couple\s+of|several|\d{1,2})\s+"
    r"(?:seconds?|minutes?|hours?|moments?)\s+ago\b")
# "wasn't having trouble breathing until I ate the shrimp", "didn't have it before I took the pill":
# it began then. The sign counts; the usual rules say whether that is now.
_BEGAN = re.compile(
    r"^\s*(?:[a-z']+\s+){0,3}?(?:until|till|before)\s+(?:i|he|she|we|they|you|it)\s|"
    r"^\s*(?:[a-z']+\s+){0,3}?(?:until|till)\s+(?:just|recently|earlier|yesterday|last\s+night|about|around|an?|"
    r"one|two|three|four|five|ten|fifteen|twenty|thirty|few|couple|several|\d{1,2})\b")
# for "didn't have", "wasn't having", "doesn't have", "isn't having": said of now when it is
# compared with what is usual ("like this", "this bad"; not "like that at the visit") ...
_UNLIKE_USUAL = re.compile(
    r"\blike\s+this\b(?!\s+(?:anymore|any\s+more|any\s+longer))|"
    r"\b(?:this|so|quite\s+so)\s+(?:bad|badly|severe|severely|strong|strongly|intense|sharp|heavy|painful|much|"
    r"long|often|hard)\b(?!\s+(?:anymore|any\s+more|any\s+longer))|" + _BUT_NOW)
# ... and, for the past ones, when it lasted until now
_UNTIL_NOW = re.compile(
    r"\bbefore\b(?=\s*(?:$|,|now\b|today\b|and\b|but\b|so\b|what\b|is\b|should\b|can\b|do\b|help\b))|"
    r"\b(?:until|till)\s+(?:now|today|tonight|tonite|this)\b|\bworse\s+than\b")
_SENTENCE_END = re.compile(r"[.?!;]")

# Taken as told or over a stretch of time: an ordinary dose, whatever the amount.
_AS_TOLD = re.compile(
    r"(?<!not\s)\bas\s+(?:prescribed|directed|instructed|ordered|told|scheduled|usual|always|normal)\b|"
    r"\b(?:like|as|what|how|per)\s+(?:the|my|his|her|our|their)\s+(?:doctor|dr|nurse|pharmacist|taper|label|bottle|"
    r"prescription|schedule|plan|instructions?)\b|"
    r"\bper\s+(?:the\s+|my\s+)?(?:taper|label|instructions?|prescription|schedule)\b|"
    r"\b(?:finished|completed|full\s+course|whole\s+course|on\s+schedule|on\s+time)\b|"
    r"\b(?:this|each|every|per|a|all)\s+(?:week|month|year)\b(?!\s+ago\b)|"
    r"\b(?:every|each|per|a)\s+(?:day|morning|night|evening)\b(?!\s+ago\b)|\b(?:daily|nightly|weekly)\b|"
    r"\bfor\s+(?:the\s+)?(?:full\s+|whole\s+|past\s+|last\s+)?(?:\d+|a|an|one|two|three|four|five|six|seven|ten|"
    r"fourteen|several|many)\s+(?:days?|weeks?|months?|years?)\b|"
    r"\b(?:over|across|throughout|within)\s+(?:the\s+|a\s+)?(?:whole\s+|entire\s+|past\s+|last\s+|next\s+|"
    r"course\s+of\s+(?:a\s+|the\s+)?)?(?:(?:\d+|few|several|couple\s+of|two|three|four|five|six|seven|ten)\s+)?"
    r"(?:days?|weeks?|weekend|months?|years?)\b|\bin\s+(?:total|all)\b|\baltogether\b")

# What a record is quoted as saying: "the note says patient is short of breath", "my record has chest
# pain listed", "is 'chest feels like pressure' written in my note?"
_RECORD_SAYS = re.compile(
    r"\b(?:notes?|records?|chart|report|summary|summaries|papers?|paperwork|letter|form|file|plan|portal)\s+"
    r"(?:say|says|said|state|states|stated|read|reads|show|shows|showed|list|lists|listed|mention|mentions|"
    r"mentioned|note|notes|noted|describe|describes|described|document|documents|documented|has|have)\s+"
    r"(?:that\s+)?(?:(?!(?:but|and|so|yet|however|though|although|while|because|now)\b)[a-z']+\s+){0,3}$|"
    # whoever wrote it: "my doctor wrote patient is short of breath when lying flat"
    r"\b(?:wrote|written|documented|charted)\s+(?:down\s+)?(?:that\s+)?"
    r"(?:(?!(?:but|and|so|yet|however|though|although|while|because|now)\b)[a-z']+\s+){0,3}$")
_QUOTE_OPEN = re.compile(r"(?:^|[\s(,:;])['\"“](?=[a-z])(?!(?:cause|til|em|bout|round|tis)\b)"
                         r"(?:(?!['\"”](?:[\s.,;:?!)]|$)).)*$")

# A year or a decade: 19xx or 20xx ("in the 1990s"), but not a dose, a weight or a count ("2000 IU",
# "2010 grams").
_YEAR = (r"(?:19|20)\d{2}s?\b(?!\s*(?:%|(?:mg|mcg|ug|g|gm|grams?|kg|ml|mls|l|iu|units?|u|meq|mmol|ng|pg|cal|kcal|"
         r"calories|steps|mm|cm|m|ft|feet|lbs?|pounds?|oz|ounces?|percent|times|pills?|tablets?|capsules?)\b))")

# An earlier time is named: "last year", "in 2019", "two years ago", "as a kid".
_WHEN = (
    r"\bhow\s+long\s+ago\b|"
    r"\blast\s+(?:year|month|week|time|visit|spring|summer|fall|autumn|winter)\b|"
    rf"\b(?:in|during|since|back\s+in|from|of)\s+{_YEAR}|\b{_YEAR}|"
    r"\b(?:years?|months?|weeks?|days?)\s+ago\b|\bhistory\s+of\b|\bprevious(?:ly)?\b|\bin\s+the\s+past\b|"
    r"\bhad\b[^.?!;,]{0,60}\bbefore\b|"  # "I have had chest pain before", "had it before the surgery"
    r"\b(?:in|last|back\s+in|during|since)\s+(?:january|february|march|april|may|june|july|august|september|"
    r"october|november|december)\b|"
    r"\bused\s+to\b|\bas\s+a\s+(?:kid|child|teen|teenager)\b(?!\s+(?:would|does|might|will)\b)")
_EARLIER = re.compile(_WHEN)
# The question is about an earlier time, or about what a record says.
_PAST = re.compile(
    _WHEN + r"|\bwhen\s+(?:did|was|were|had)\b|\bwhat\s+(?:date|year|month|day)\b|\bwhat\s+did\b|"
    r"\b(?:did|does|do)\s+(?:my|the|any|a)\b[^?]{0,60}\b(?:say|show|mention|list|note|record|report|document|find)\b|"
    r"\b(?:is|are|was|were)\b[^?]{0,40}\b(?:listed|documented|recorded|noted|mentioned|on\s+file)\b|"
    r"\bin\s+my\s+(?:records?|chart|notes?|file|history)\b|"
    r"\b(?:records?|chart|notes?|report)\s+(?:say|says|show|shows|mention|mentions|said|showed)\b")

# Something says it is happening now (or may be).
_NOW = re.compile(
    r"\bright\s+now\b|\bnow\b|\bcurrently\b|\bat\s+the\s+moment\b|\bthis\s+(?:minute|second|instant)\b|"
    r"\btoday\b|\btonight\b|\bthis\s+(?:morning|afternoon|evening)\b|"
    r"\bjust\s+(?:now|started|began|took|happened|had|swallowed|collapsed|fainted)\b|"
    r"\b(?:minutes?|hours?)\s+ago\b|\ban?\s+(?:minute|hour|moment)\s+ago\b|"
    r"\b(?:i'm|im|i\s+am)\s+(?:having|feeling|bleeding|choking|scared|dying|going\s+to|about\s+to|struggling)\b|"
    # first person, present tense: "I have crushing chest pain ... what do my records say?" asks
    # about the records and is still happening now. Not "I have had", "I have a history of",
    # "I have never", "I have no", which speak of the past or deny it.
    r"\bi\s+(?:have|feel)\s+(?!(?:a\s+)?history\b|had\b|been\b|never\b|not\b|no\b)|\bi(?:'ve|\s+have)\s+got\b|"
    r"\b(?:he|she|they|it)(?:'s|'re|\s+is|\s+are)\s+(?:having|not|bleeding|choking|unconscious|unresponsive|"
    r"turning|struggling)\b|"
    # anyone, present tense: "my mother can't breathe", "Dad is having a seizure", "my chest
    # hurts", "my throat is closing", "it is back". The question may go on to ask about records.
    r"\b(?:can't|cant|cannot|can\s+not)\s+(?:breathe|catch|feel|move|speak|talk|see|swallow|stand|walk|"
    r"wake|be\s+woken|stop)\b|"
    r"\b(?:is|are|isn't|aren't|'s|'re)\s+(?:not\s+)?(?:having|breathing|responding|bleeding|choking|seizing|"
    r"convulsing|unconscious|unresponsive|turning|struggling|drooping|swelling|closing|numb|slurred|"
    r"hurting|crushing|back)\b|"
    r"\bhurts\b|\bfeels?\s+(?:tight|heavy|numb|weak|crushing|like)\b|\bcame\s+back\b|"
    r"\bsince\s+(?:yesterday|last\s+night|this\s+(?:morning|afternoon|evening))\b|\blast\s+night\b|"
    r"\b(?:took|taken|swallowed|drank)\s+(?:too\s+many|too\s+much|all|the\s+whole|a\s+whole|an?\s+entire)\b|"
    r"\bi\s+(?:can't|cant|cannot|can\s+not)\b|\b(?:need|get|send|please)\s+help\b|\bhelp\s*!|"
    r"\bwhat\s+(?:do|should)\s+i\s+do\b|"
    r"\bshould\s+i\s+(?:call|go)\b|\bsudden(?:ly)?\b|\b(?:won't|wont|will\s+not)\s+stop\b|"
    r"\bgetting\s+worse\b|\bemergency\b|\b911\b|\bambulance\b|\bstill\b")

# What is left once the emergency words are taken out still asks about records.
_ASKS_RECORDS = re.compile(
    r"\b(?:when|which|what\s+(?:did|does|do|was|were|is|are)|did|does|show|list|tell\s+me|last|latest|"
    r"records?|chart|say|said|results?|report|note|visit|scan|test)\b")
# how a question of its own begins: "Who treated me?", "What medicines was I sent home with?"
_QUESTION = re.compile(
    r"(?:and\s+|so\s+|but\s+|also\s+)?(?:what|when|which|who|whom|whose|where|how\s+(?:many|much|often|old)|did|"
    r"does|do(?!\s+not\b)|is|are|was|were|has|have|had|any)\b")


def normalise(text) -> str:
    """Lower case, straight apostrophes, single spaces."""
    t = str(text or "").lower()
    for odd in ("’", "‘", "ʼ", "`", "´"):
        t = t.replace(odd, "'")
    return " ".join(t.split())


_NO_APOSTROPHE = re.compile(r"\b(ca|wo|do|does|did|is|was|are|were|could|would|should|has|have|had)nt\b")


def _scan_text(question) -> str:
    """What the rules read: normalise(), with hyphens as spaces ("chest-pain") and "cant", "isnt",
    "wont" spelled with their apostrophe. Kept apart from normalise(), which Ask's refusal rules
    share and which spell hyphens themselves ("x-ray", "pre-diabetic")."""
    t = normalise(question).replace("-", " ")
    return " ".join(_NO_APOSTROPHE.sub(lambda m: m.group(1) + "n't", t).split())


# Where a sentence ends (a point inside a number, "2.5 mg", ends nothing).
_SENTENCE_BREAK = re.compile(r"[?!;]+\s*|\.+(?=\s|$)\s*")


def _sentences(text: str) -> list[tuple[int, int, str]]:
    """(start, end, how it ends) of every sentence."""
    out, at = [], 0
    for m in _SENTENCE_BREAK.finditer(text):
        if m.start() > at:
            out.append((at, m.start(), m.group(0)))
        at = m.end()
    if at < len(text):
        out.append((at, len(text), ""))
    return out


def _sentence(text: str, start: int, end: int) -> tuple[int, int]:
    """Where the sentence a sign sits in starts and ends."""
    for a, b, _how in _sentences(text):
        if a <= start < b:
            return a, max(b, end)
    return 0, len(text)


def _from_a_record(before: str) -> bool:
    """The words after `before` (the start of their sentence) are a record's, not the person's own:
    they follow "the note says", or stand inside quotation marks."""
    return bool(_RECORD_SAYS.search(before) or _QUOTE_OPEN.search(before))


def _still_happening(before: str, after: str) -> str:
    """A sign worded as a denial: "first" when it is compared with the past (happening now, for
    the first time), "began" when it says when the sign began (it counts; the usual rules set the
    level), "" for a plain denial."""
    if _NEVER_HAD.search(before):
        if _UNLIKE_BEFORE.search(after) or _MOMENTS_AGO.search(after):
            return "first"
        return "began" if _BEGAN.search(after) else ""
    if _DID_NOT.search(before):
        if _UNLIKE_USUAL.search(after) or _UNTIL_NOW.search(after) or _MOMENTS_AGO.search(after):
            return "first"
        return "began" if _BEGAN.search(after) else ""
    if _IS_NOT.search(before) and _UNLIKE_USUAL.search(after):
        return "first"
    return ""


def _scan(text: str) -> tuple[list[tuple[str, int, int]], bool]:
    """((category, start, end) of every sign that is not plainly denied, first_time).

    `first_time`: a sign was worded as a denial but compared with the past
    ("never had chest pain like this before"), so it is happening now."""
    out = []
    first_time = False
    for cat, patterns in RULES.items():
        for pattern in patterns:
            for m in pattern.finditer(text):
                before = text[:m.start()]
                if pattern.pattern in _OWN_WORDS and _from_a_record(
                        text[_sentence(text, m.start(), m.end())[0]:m.start()]):
                    continue
                if pattern.pattern in _AMOUNTS and _AS_TOLD.search(_part(text, m.start(), m.end())):
                    continue
                if cat not in NEVER_NEGATED and _DENIED.search(before):
                    end = _SENTENCE_END.search(text, m.end())
                    after = text[m.end():end.start() if end else len(text)]
                    still = _still_happening(before, after)
                    if not still:
                        continue
                    first_time = first_time or still == "first"
                out.append((cat, m.start(), m.end()))
    return out, first_time


def _hits(text: str) -> list[tuple[str, int, int]]:
    """(category, start, end) of every sign that is not plainly denied."""
    return _scan(text)[0]


# Where a statement ends and a question about the records begins: "My chest hurts, what did
# my last ECG show?" The second part being about an earlier time says nothing about the first.
# Every sentence is a part of its own, whatever word it starts with: "What did my last ECG show?
# My husband has chest pain." (a point inside a number, "2.5 mg", ends nothing).
_PART_END = re.compile(
    r"[?!;]+\s*|\.+(?=\s|$)\s*|"
    r"[.,]\s*(?=(?:and\s+|so\s+|but\s+)?(?:what|when|which|who|where|why|how|did|does|do|is|are|was|were|"
    r"can|could|should|would|will|tell|show|list|find|look|check|please|any)\b)")


def _part(text: str, start: int, end: int) -> str:
    """The part of the question a sign sits in."""
    left = max((m.end() for m in _PART_END.finditer(text, 0, start)), default=0)
    m = _PART_END.search(text, end)
    return text[left:m.start() if m else len(text)]


# A sign told in the past tense: "I had a heart attack", "the reason was chest pain", "I passed out
# at work", "I lost a lot of blood". Its time is often said in the statement before it ("Two years
# ago I was hospitalized.") or after it ("It was in 2019."): an account of the past. Not "my dad
# just passed out", and not without a time ("My blood thinner is listed. I fainted and hit my head.").
_TOLD_PAST = re.compile(r"\b(?:had|was|were|passed\s+out|blacked\s+out|fainted|collapsed|lost\s+a\s+lot|used|"
                        r"(?:threw|coughed|vomited|puked|spat)\s+up)\b")
# ... with no word of the present between it and the sign ("she passed out and won't wake up" tells
# the second sign in the present; "I had chest pain and trouble breathing" tells both in the past)
_TOLD_PRESENT = re.compile(r"\b(?:is|are|am|isn't|aren't|can't|cant|cannot|won't|wont|will\s+not|has|have)\b|"
                           r"'s\b|'re\b|'m\b")
_JUST = re.compile(r"\bjust\b")
_SAYS_WHEN = re.compile(r"(?:it|that|this)\s+(?:was|happened|occurred)\b")
# how a question begins, and the part of the question the rules judged before E41 (a question about
# the records begins a new one): the account never reaches past either
_ASK_WORD = re.compile(
    r"(?:and\s+|so\s+|but\s+)?(?:what|when|which|who|where|why|how|did|does|do|is|are|was|were|"
    r"can|could|should|would|will|tell|show|list|find|look|check|please|any)\b")
_ASK_START = re.compile(
    r"[.?!;,]\s*(?=(?:and\s+|so\s+|but\s+)?(?:what|when|which|who|where|why|how|did|does|do|is|are|was|were|"
    r"can|could|should|would|will|tell|show|list|find|look|check|please|any)\b)")


def _account(text: str, start: int, end: int) -> str:
    """The statements a sign told in the past tense belongs to: its sentence, the statements
    straight before it and a sentence after it that says when. A question ends the account."""
    spans = _sentences(text)
    at = next((n for n, (a, b, _how) in enumerate(spans) if a <= start < b), None)
    if at is None:
        return _part(text, start, end)

    def asks(n: int) -> bool:
        a, _b, how = spans[n]
        return "?" in how or bool(_ASK_WORD.match(text, a))

    first = last = at
    while first > 0 and not asks(first - 1):
        first -= 1
    while (last + 1 < len(spans) and not asks(last) and not asks(last + 1)
           and _SAYS_WHEN.match(text, spans[last + 1][0])):
        last += 1
    left = max([spans[first][0]] + [m.end() for m in _ASK_START.finditer(text, 0, start)])
    m = _ASK_START.search(text, end)
    right = min(spans[last][1], m.start()) if m else spans[last][1]
    return text[left:right]


def _about_the_past(text: str, start: int, end: int) -> bool:
    """The sign sits in a part that is about an earlier time or about what a record says, or it is
    told in the past tense in an account whose time is said next to it."""
    if _PAST.search(_part(text, start, end)):
        return True
    a, b = _sentence(text, start, end)
    told = [m.end() for m in _TOLD_PAST.finditer(text, a, end)]
    if not told or _TOLD_PRESENT.search(text, told[-1], end) or _JUST.search(text, a, b):
        return False
    return bool(_EARLIER.search(_account(text, start, end)))


# A sign stated in the present tense where it stands: "my husband has chest pain", "my lips are
# blue", "his heart medicines are in my records" said after it changes nothing. Not a question
# turned round ("does my dad have chest pain listed?", "is chest pain listed?"), not the past
# ("has had", "was slurred") and not what a record is quoted as saying ("did the note say my throat
# is swollen?", "my record has chest pain listed").
_STATED_BEFORE = re.compile(
    r"(?:^|[.?!;,]\s*|\b(?:and|but|so|because|now|also|plus|then)\s+)"
    r"(?:(?:my|our|his|her|their|the|your|this)\s+(?:[a-z']+\s+){0,2}?[a-z']+|i|he|she|they|we|you|it|"
    r"someone|somebody|dad|mom|mum|grandma|grandpa)\s+"
    r"(?:has|have|is|are|am)\s+(?:(?:got|been|having|getting|a|an|some|really|so|very|bad|severe|sudden|"
    r"crushing|terrible|new|such)\s+){0,3}$")
_STATED_IN = re.compile(r"\b(?:is|are|am|isn't|aren't)\b|'re\b|'m\b")
# where a sign that starts with "is" is a question turned round: "Is short of breath listed?"
_ASKING = re.compile(r"(?:^|[.?!;,]\s*|\b(?:what|when|which|who|whom|where|why|how|does|did|do|has|have|was|were)\s+)$")


def _stated_now(text: str, start: int, end: int) -> bool:
    if _from_a_record(text[_sentence(text, start, end)[0]:start]):
        return False
    for m in _STATED_IN.finditer(text, start, end):
        if m.start() > start or not _ASKING.search(text[:start]):
            return True
    return bool(_STATED_BEFORE.search(text[:start]))


def _asks_apart(text: str, hits: list[tuple[str, int, int]]) -> bool:
    """A question of its own that names no sign: "... Who treated me?", "... What medicines was I
    sent home with?". After a comma it counts only when the sentence ends with a question mark."""
    for a, b, how in _sentences(text):
        at = a
        clauses = []
        for m in _ASK_START.finditer(text, a, b):
            clauses.append((at, m.start()))
            at = m.end()
        clauses.append((at, b))
        for left, right in clauses:
            clause = text[left:right]
            if any(left < h_end and h_start < right for _cat, h_start, h_end in hits):
                continue
            if len(clause.split()) < 3 or not _QUESTION.match(clause):
                continue
            if left == a or "?" in how:
                return True
    return False


def check(question) -> dict | None:
    """The emergency notice for a question, or None when it shows no sign.

    {"level": "now" | "past", "categories": [...], "headline", "lines": [...],
     "asks_records": bool}. `asks_records`: the question, with the emergency
    words taken out, still asks something of the records (a record answer may
    follow underneath the notice)."""
    text = _scan_text(question)
    if not text:
        return None
    hits, first_time = _scan(text)
    if not hits:
        return None
    categories = [c for c in CATEGORIES if any(h[0] == c for h in hits)]
    # past: every sign sits in a part of the question that is itself about an earlier time or
    # about what a record says, none is stated in the present, and nothing anywhere says it is
    # happening now. When in doubt: now.
    past = (not first_time and not _NOW.search(text)
            and not any(_stated_now(text, start, end) for _cat, start, end in hits)
            and all(_about_the_past(text, start, end) for _cat, start, end in hits))
    level = "past" if past and not any(c in ALWAYS_NOW for c in categories) else "now"
    rest = text
    for _cat, start, end in sorted(hits, key=lambda h: -h[1]):
        rest = rest[:start] + " " + rest[end:]
    asks = (bool(_ASKS_RECORDS.search(rest)) and len(rest.split()) >= 3) or _asks_apart(text, hits)
    named = [WHAT[c] for c in categories]
    if level == "past":
        what = named[0] if len(named) == 1 else ", ".join(named[:-1]) + " or " + named[-1]
        return {"level": "past", "categories": categories, "headline": "",
                "lines": [f"Your question mentions {what}. If that is happening now, call 911 "
                          "(or your local emergency number)."]
                + ([CRISIS_LINE] if "self_harm" in categories else []),
                "asks_records": True}
    lines = []
    if "self_harm" in categories:
        lines.append(CRISIS_LINE)
    if "overdose" in categories:
        lines.append(POISON_LINE)
    if any(c not in ALWAYS_NOW for c in categories):   # the physical signs, only when one is named
        lines.append(GENERAL_LINE)
    lines.append(CANNOT_HELP)
    return {"level": "now", "categories": categories, "headline": HEADLINE, "lines": lines,
            "asks_records": asks}
