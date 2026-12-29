# Review decisions, 29 December 2026

The reviewer approved five tools as drafted: detect language, list chat models, and the three document tools.

Five were changed. Reasons are in the reviewer's words, with spelling corrected.

## SARVAM_TRANSLATE_TEXT

**Reason:** Should ask for permission, and auto translate all the document to English. If the document is in English, it should confirm if the translation is required in some other language.

**Change:** Asks first. English is now the default. If the text is already English, it translates nothing and asks which language is wanted.

## SARVAM_TRANSLITERATE_TEXT

**Reason:** Always need approval. If this is required then it must be approved.

**Change:** Now asks every time.

## SARVAM_GENERATE_SPEECH

**Reason:** Approval always needed if speech is required.

**Change:** Now asks every time.

## SARVAM_ASK_MODEL

**Reason:** If a translation is required for the agent, it should always be approved by the user.

**Change:** Now asks every time, for translation or anything else.

## SARVAM_TRANSCRIBE_AUDIO

**Reason:** Yes, should ask first to transcribe audio.

**Change:** Now asks every time. The reviewer first approved it as drafted, then agreed when Claude pointed out that a recording costs money and can be private.

## The rule this became

Anything that costs money asks first, except language detection. It is now an automatic check, so the agent cannot skip it.
