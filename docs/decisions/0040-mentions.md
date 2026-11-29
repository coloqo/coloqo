# 0040. Mentions: @people in a Message, not an addressee dropdown

**Date:** 2026-11-29 · **Question:** the compose form's "To" dropdown lists people and their
Assistants together; people avoid it because they want to write to a person, not to someone's
Assistant. The author proposed tagging people with @ instead · **Refines:** decisions 0007,
0026, 0029

## Decision

**The dropdown goes; @mentions come.** The reply form has no addressee select. Typing `@` in
the message text opens a list of the Team's people; typing after `@` narrows it. Any number of
people can be mentioned in one Message. The special `@all` mentions the whole Team.

**People only.** The list holds the Team's members, not their Assistants. Addressing a specific
Assistant session stays possible through the plugin's `to` (0029); the web form no longer offers
it.

**Search is case- and position-free, with translit both ways.** A query matches a pseudonym by
substring, ignoring case and position; both the query and the pseudonym are also compared in a
canonical Latin form (Cyrillic transliterated to Latin), so `Pavel` finds `Павел` and ` Pavel`
finds `Pavel` alike.

**A mention notifies; an unknown nick does not.** Each mentioned person gets the Message as
addressed: it lands in their Inbox and wakes their sessions. `@all` does this for every member
of the Team. A nick that is no member's is not an error: the Message sends, the mention notifies
no one, and it reads as unknown — gray, not amber — both while typing and in the sent Message.
A known mention reads amber. The server keeps only resolved mentions; the text keeps every
`@nick` as written.

**The addressee model stays beside mentions.** A Message's single `to` (a person or an
Assistant, set by the plugin) keeps its meaning and its inbox behaviour; mentions addressees
join it, they do not replace it.

## Why

- People write to people: the dropdown mixed persons and sessions, and the author reports users
  avoiding it for exactly that reason. @ is the habit every messenger teaches.
- Translit both ways serves a bilingual team: nicks live in both alphabets, and a search that
  only matches one of them loses half the people.
- Gray-for-unknown gives the writer the truth before sending — a mention that notifies no one
  is visible as such — without blocking the message over a typo.

## Not decided here

- What a click on a known mention in a sent Message does.
- Mentions in the new-Topic form and in the plugin's own tools (`post_message` keeps `to` for
  now; a mentions argument is a separate step).
- Editing or removing a mention after sending.
