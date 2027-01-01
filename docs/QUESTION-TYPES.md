# Question types

What each question type does, how it is stored, and the interfaces between the modules that build it.

The app quizzes its user every day on their own notes. A language model (LLM) writes cards from the notes. A card has a
question, an answer and a quote from the notes, and comes back by spaced repetition according to its rating: Again, Hard,
Good or Easy. The one card without a quote is an [AI-chosen card](#ai-chosen-cards). A quiz day runs from 4 in the
morning to 4 in the morning.

## Ratings and when a card comes back

A rating answers "How well did you know it?". The code and the database keep the names and numbers of FSRS; the pages
say this (`RATING_LABELS` in `quiz/web/quiz_pages.py`), and this document uses the names of the code:

| In the code (`Rating`) | On the pages |
|---|---|
| Again (1) | Not at all |
| Hard (2) | Partly |
| Good (3) | Well |
| Easy (4) | Perfectly |

**The schedule is in whole days**, because there is one quiz a day. With the learning steps of minutes that FSRS has by
default, Again, Hard and Good on a new card would all just mean "tomorrow". So the scheduler has no learning or
relearning steps, and no fuzzing, which moves due times a little at random: the same answer always brings a card back
on the same day.

- FSRS counts quiz days, not hours: it is given the same time of day for every quiz day. So a quiz a few minutes earlier
  or later than the last one makes no difference. A card is due at noon of the quiz day it comes back.
- After **Again** ("Not at all") a card always comes back the next quiz day, also when FSRS would wait longer, as it does
  for a card that was known well for long. The rest of what FSRS remembers stays as it made it.
- After **Good** ("Well") a card waits at least 2 quiz days, and after **Easy** ("Perfectly") at least 4. After a few
  misses in a row FSRS would ask it again the next day, even after "Perfectly". When FSRS waits longer, its day counts.
  After **Hard** ("Partly") there is no minimum, so that can still be the next day.
- A card is due for the whole quiz day in which its due time falls. A card answered in the evening that comes back
  "tomorrow" is also in a quiz early the next morning.
- A card answered on the current quiz day is never asked again that day, also not in an extra round.
- For the types the app rates itself, the answer page says when the card comes back: "This card comes back tomorrow.",
  "in 2 days", from 14 days "in 2 weeks", from 60 days "in 2 months" and from 2 years "in 2 years", rounded to the
  nearest whole number. The days are quiz days.
- For typed questions, the four ratings are radio buttons that show only their name. The suggested one is selected, and
  **Next** saves the selected one and shows the next card. Without a suggestion none is selected. **Next** then saves
  nothing, and the app says "Choose how well you knew it first." above it and leaves the answer on the page.

## Decisions

| Topic | Decision |
|---|---|
| Flashcards | Gone. Existing ones become free-text questions, keeping their review history |
| Tap types (no LLM needed to check) | Multiple choice, order events, match pairs, place in time, around the same time, sort into groups, spot the mistake |
| Typed types (graded by the LLM) | Free text, who or what am I, compare across topics, defend a view |
| Interaction | Tap only, no drag and drop, no JavaScript beyond HTMX |
| Mistakes in order / match / timeline / sort / spot | One retry. Right first time = Good, right on the retry = Hard, otherwise Again |
| Long types (compare, defend) | One per day when there is one to ask, always the last card of the session |
| Order of the cards | Due cards first, those due longest first, then new cards. Equally urgent ones come in random order: those due on the same quiz day, and all new cards of all topics |
| Defend a view | Two rounds: the user's case, the LLM's objection, the user's reply, then the verdict |
| Grounding | Everything comes from the user's notes. Every item in a card has its own quote, with the words of the notes. The exceptions are marked "AI-chosen": an [AI-chosen card](#ai-chosen-cards), and [years that a timeline was missing](#years-that-the-notes-dont-have) |
| Cards that make sense | A second request lets the LLM judge each new free-text, order, match, sort and defend-a-view card, and shortens a free-text answer with something extra where a clean cut can do it. Better no card than a bad one |
| LLM | Ollama, the Claude API or the OpenAI API. **Ollama comes first**: it is what `.env.example` fills in. One model can make the cards (the card maker) and another judge what is typed in a quiz (the answer checker), which also tries out another answer on new free-text cards |

## The types

Kind names are the values of `Card.kind`.

| Kind | What the user sees | Rating |
|---|---|---|
| `multiple_choice` | A question with 4 options | Right = Good, wrong = Again. Saved at once, no retry |
| `order_events` | 3-5 events in random order, to tap from first to last | One-retry rule, saved at once |
| `match_pairs` | 3-5 items and their matches in random order, to tap in pairs: an item, then its match | One-retry rule, saved at once |
| `timeline_order` | 3-5 times in order, and names in random order to tap to them: a time, then its name. "Place in time" on the pages; see "Timeline" | One-retry rule, saved at once |
| `same_time` | "Persia: who ruled around the time of Pericles?" with 4 names from that topic. "Around the same time" on the pages; see "Questions about two topics" | Right = Good, wrong = Again. Saved at once, no retry |
| `sort_groups` | 4-6 statements, each with a button for each of the 2-3 groups | One-retry rule, saved at once |
| `spot_mistake` | A short passage from the notes with one fact changed, to tap the wrong word | One-retry rule, saved at once |
| `free_text` | A question, with a box to type an answer | LLM verdict suggests a rating, the user can override |
| `who_am_i` | One clue, from hard to easy. The user guesses or asks for the next clue | First clue = Easy, last clue = Hard, in between = Good, not guessed = Again. Suggested, the user can override |
| `compare_topics` | A question linking two of the user's topics | LLM verdict suggests a rating, the user can override |
| `defend_view` | A view to defend with the notes, in two rounds | LLM verdict suggests a rating, the user can override |

Rules for all types:

- A quote has the words of the notes. A model may slip when it copies, such as a changed or dropped word. A quote that
  is still close enough is accepted. When all its words are right, it is stored as the model wrote it. When a word
  differs, the card gets the whole sentence, or sentences, of the notes instead, on one line. A quote that is not in the
  notes drops the card.
- After answering, the user sees the right answer and what the notes say. For types with several items, each item shows
  its own quote, and the ones the user got wrong stand out.
- Every typed question has an **I don't know** button. It counts as a wrong answer and never calls the LLM.
- When the LLM can't be reached, a typed question shows the answer and the user rates themselves, with a short notice. In
  "defend a view" this can happen in either round, and what was typed is never lost.
- **Edit** and **Remove** work for every type. For types with several items, the edit form has one field per text.
  Both are in the lists of cards on the topic page. A removed card is found there with the search, and can be put back,
  with its answers and schedule.
- During the quiz the edit form opens below the question or answer. Opening it and **Cancel** keep what was typed there.
  Saving below a question starts it again with the new texts, so what was typed is gone. Saving below an answer leaves
  the answer and the chosen rating as they are.

### Multiple choice and free text

These are the normal cards. One request per section makes both kinds.

- The LLM is asked for a card for every idea worth remembering: usually 6 to 10, and never more than 10. Every
  question must be clear on its own, ask one thing and not hold its answer.
- The request also gets the section before this one, only to know who the notes are about: a section often says "he"
  where the one before it has the name. The first section has none. Quotes are still only looked for in the section
  itself, so a card about the one before is dropped.
- More cards take longer to make: on a small home computer about 1.5 minutes per section for the normal cards (with
  2 to 4 cards it was about 45 seconds), not counting the check of each free-text card.
- A multiple-choice card has 4 choices, with the answer among them. Models often end the answer with a full stop and
  not the choice, so an answer and a choice that differ only in case or in a full stop at the end are the same. The
  card stores the choice's text as its answer. The 4 choices must differ by that same comparison.

#### Which cards are left out

A card is set aside when it is about a small detail, or when it is a free-text card whose question another answer fits
too (see "Which questions are fair"). It is saved, but it is in no quiz and in no count of cards. The topic page lists
these cards under "Left out", each with its reason, and for the second reason with the other answer. **Put back** makes
one a normal new card and forgets the other answer. They have no Edit or Remove before that.

- When all multiple-choice and free-text cards of a section are saved, the card maker rates them together in one
  extra request: 1 (a detail), 2 (good to know) or 3 (changes how you see the subject). Only the 1s are set aside.
- The request holds the title of the topic, and each question with its answer. It lets the model use what it knows
  besides the notes, because it only chooses: no question, answer or quote changes. Of the other requests that make
  cards, only the search for another right answer does so too, and that answer never gets into a card.
- Special cards, comparisons, imported cards and cards made before are not rated. A section without normal cards
  costs no extra request.
- When in doubt, a card stays in the quiz. All cards of the section stay when the request fails, without an error on
  the page, and also when making or checking them failed halfway, without the request. A card that was answered or
  removed during the request stays as it is.
- A card that is already in a quiz in progress when it is set aside is skipped there.
- "Regenerate cards" deletes the left-out cards too, also those that were put back, and rates and checks the new ones.

### Free text

What the user types is compared with the card's answer, and everything that is missing counts against them. So the
answer must hold what the question asks for and nothing more.

- The prompt says so: a whole sentence of the notes that also tells something else is shortened, and a "why" gets the
  reason. When the notes don't say it, the model asks another question. It asks "why" or "what caused" only when the
  notes give the cause: from "It was the bakery's hardest winter: the oven broke twice and the bread was gone by noon"
  it may ask what happened that winter, not what caused it.
- The prompt also asks that a "why" has only one sensible answer, because another good reason would count as wrong. When
  someone who knows the subject could give another reason than the notes do, the question says what the reason in the
  notes is about without giving it away: not "Why did the bakery do well?" but "What about the bakery's location helped it
  do well?". When that cannot be done, the model makes no card about it.
- A card that passes the app's checks is judged by the LLM in a second request. It gets the question and the answer, but
  **not** the section, on purpose: with the notes in view the model finds everything in the same sentence fitting, and
  missed the bad cards. It says what in the answer was not asked for and whether the answer answers the question. So
  each free-text card costs one extra request.
- A card that does not answer its question is dropped. A card that does, with nothing extra and a good verdict, is
  saved as it is. Without a good verdict and without the model naming something extra, it is dropped. "nothing", "none"
  and "n/a" name nothing.
- For a card that answers its question but holds something extra, a third request asks for a shorter answer, also
  when the verdict calls it good: such a reply contradicts itself. The question and the quote stay the same.
- The app only takes a clean cut. Comparing words without case and punctuation, what was left out must be one piece
  that starts at a comma, a semicolon or the word "and", does not pass the end of a sentence, runs to the end of the
  answer or to the next comma, and is not the start of the answer. So "The oven broke twice, which cost a week of
  sales" may become "The oven broke twice", but "The old miller and the baker both retired" may not become "The old
  miller retired". A sentence ends at a full stop, "!", "?" or "…" with a space after it, also the full stop of an
  abbreviation such as "c. 1050". A comma without a space after it, as in "10,000", does not count. "and" is English
  only: in other languages just commas and semicolons count, so fewer answers are shortened there.
- Without a clean cut the card keeps its whole answer: something extra is better than no card. So nothing can get into
  a card that was not in its answer before.
- A shortened answer is logged, old and new, as are a kept whole answer and a dropped card with what was wrong.
  `scripts/eval_generation.py` prints all three, and is where you see them.
- As with puzzles, only new cards from the LLM are judged: not imported, saved or edited ones, and not comparisons.
- Multiple-choice cards are not judged: their answer is tapped, not typed.

#### Which questions are fair

The reader is marked wrong when their answer differs in meaning from the card's. So a question to which another answer is
right too, such as "Why did the bakery do well?" when the notes give one reason and there was a second, punishes a reader
who knows the subject. The prompt asks for no such question, but a model does not see this well while it writes ten
cards. So new free-text cards are checked afterwards (`quiz/llm/fairness.py`), per section, after the importance rating
and before the special card:

1. **Suspect** (card maker, one request for all typed cards of the section): which questions have another right answer?
2. **Grade** (answer checker, per suspected card): the other answer is graded as if the reader had typed it. "correct":
   the question is fair, done. "partial" or "wrong": it is unfair.
3. **Rewrite** (card maker): a new question, answer and quote. They pass what a new free-text card passes: the quote is in
   this section, and the answer check, which may shorten the answer. Otherwise there is no rewrite.
4. **Once more** steps 1 and 2 for the new card alone. When it is fair, it takes the place of the old texts. The card
   keeps its id and its schedule. A rewrite is only logged.
5. No rewrite, or still unfair: the **original** card is set aside, with the other answer of step 1. Its question, answer
   and quote stay as they were. There is never a second rewrite.

- Only new free-text cards of the LLM are checked: from new notes and "Regenerate cards". Not multiple choice, special
  cards, comparisons, imported, edited or put-back cards, cards made before, or cards that the rating called a detail.
  When the rating failed, all typed cards of the section are checked.
- When in doubt, a card stays as it is and in the quiz. A failed request ends the check of this section, so that a model
  that hangs does not cost minutes per card. The cards already handled stay handled, nothing is shown on the page, and the
  next section is checked again. An answer to step 1 with other numbers or another form counts as a failed request.
- A card that was answered, removed or edited during the check is not changed or set aside. Edited means that its question
  or answer is no longer the text that was saved, so saving the edit form without a change is no edit.
- Nor is the card that today's quiz is asking right now: what the reader is typing must not be graded against another
  question. A card further on in the quiz comes with its new texts, or is skipped.

### Order, match and sort

- Items appear in a random order that stays the same while the user answers. They are shuffled again each time the card
  comes up. The events are never shown in the right order by accident.
- Tapping fills the next empty place. Tapping something already placed takes it out again.
- **Check** appears once everything is placed.
- After a wrong first try, the right ones are marked and locked, and the user redoes only the others.

#### Which puzzles are kept

A puzzle can have a correct form and real quotes and still be nonsense, such as a period, a god and a king matched with
loose facts. So a section often gives no puzzle, on purpose: most notes do not have what one needs.

- The prompts ask for one sort of thing (match and sort) and for events that happened at a moment (order). The model
  first writes what the items, matches or groups are, and when each event happened. These fields only make it think:
  they are never stored or shown, and a card without them is valid.
- The app checks what it can: no match names an item, and no statement names a group. Of the time the model gives for an
  event (`when`), every run of digits must be a whole run of digits in the notes: "490 BC" fits "490BC" and "4 May" fits
  "May 4th", but "35" does not fit "356". A `when` without digits must have all its words in the notes, in that order.
  No two events have the same date: two `when` with a digit that are equal once "in", "on", "at", "the" and "year" are
  dropped from their start.
- A card that passes is judged by the LLM in a second request, which gets the section and the puzzle. It is saved only
  when the answer says it is good. So each checked puzzle costs one extra request. A dropped one is logged with the
  LLM's reason.
- Only new cards from the LLM are judged, not cards from `scripts/import_cards.py`, saved ones or edited ones.
  [Views to defend](#which-views-are-kept) are judged in the same way.

### Timeline

Called "Place in time" on the pages. "Kings and queens of England: who ruled when?" with the times in order, such as
"from 1485 to 1509", and the names shuffled. It plays like match pairs, with its own words on the page. The edit form has "Name 1", "When 1" and so on.

No model writes these cards. The button "Make timeline questions" of a topic marked as History or Philosophy reads its
unread notes for the [timeline](ARCHITECTURE.md#the-timeline), looks up the [years that are
missing](#years-that-the-notes-dont-have), and the app then makes the questions from what is on it
([generation/timeline.py](../quiz/generation/timeline.py)), also when not all notes could be read. With "Place in time"
switched off in Settings, the button is grey and says to switch it on, and nothing is read or searched.

- **One kind per question**, and for people one group: a king and a battle never share one, as most battles fall inside a
  reign. The app writes the question: "<group>: who ruled when?", "who lived when?" or "who worked when?" for people, and
  "<title of the topic>: what happened when?" for events or "which was when?" for empires and ages. People without a
  group are a group of their own, asked with the title of the topic.
- **One thing comes before another** when it starts earlier *and* ends earlier. So lives that overlap are fine, and two
  empires that overlap. An empire inside a longer one is not, nor a battle inside a war, nor two events in one year. When
  one has no end, only the starts count. With a century, the first must end before the second starts. "c." is ignored,
  as the dates of one book fit each other.
- **A year of the notes and one of the internet** may be counted or dated differently. Between those two, both the starts
  and the ends must differ by at least 3 years, as sources count a year of a reign one or two apart, and without a known
  end there is no clear order. Before 1000 BC datings can differ by decades. So when either of the two starts before
  that, the first must be clearly over when the second starts: at least 10 years before, with both taken 50 years wider
  on both sides, as with "c.", and a century whole.
- **The words for the time must not give it away or blur it.** A thing whose own name is in them gets no question, and
  neither does a decade, such as "the 1840s": it counts as its first year, while its other years are just as right.
  Both stay on the list. Two things clash when the words for the time of one have the name of the other.
- **What does not fit goes out:** as long as two things have no clear order, the one with the most such clashes leaves,
  and of several with as many the one read last. So an empire that spans all the others leaves, and not the others. Two
  things with the same words for their time clash too. Then each thing that left but clashes with none that stayed comes
  back, in the order of reading. All this is done for the years of the notes first, and then for the years of the
  internet that fit them, so that those never push out a year of the notes.
- **Groups:** 3 to 5 things are one question. From 6 on, groups of 4 overlap, about one for every three things: nine
  kings give the 1st to 4th, the 3rd to 6th and the 6th to 9th.
- **Nothing twice:** a question is only made when it has a thing whose time no card of the topic asks yet, removed cards
  too. A timeline question asks it when it has the name, or the same words for the time from the same sentence, so that
  a name changed by hand does not bring the question back. So does an order-events card that quotes the same sentence,
  unless the year is from the internet, as that sentence does not say it, and a match-pairs card with a pair that has
  both the name and the words for the time. While AI-chosen questions are off, only years of the notes are asked, and
  AI-chosen cards don't count, as they are not asked.
- A card is a **snapshot** with its own names, times and quotes. It belongs to the newest notes it quotes: "Delete notes"
  of those deletes it, and of older ones leaves it. "Regenerate cards" leaves it, with its schedule and answers.
- The topic page lists these cards under "Timeline questions", the newest first, and they are not counted in the list of
  notes. Which section a card is in follows from its kind first, and then from whether it is AI-chosen.

#### Years that the notes don't have

People and empires whose notes give no year are on the list without one. The same tap can look them up on the internet, so
that they get questions too. Say the notes call Lady Jane Grey a queen and never say when.

- **When:** only after a tap, after the notes are read, when the card maker can search (Claude, or the mock for the demo)
  and AI-chosen questions are on. Not after a reading that failed. The button is there while notes are unread or years are
  to be looked up, and then says that this costs extra.
- **One request per tap**, with at most 3 searches, for at most 12 names, in the order they were read. A next tap does the
  rest. It gets the title of the topic and the names, kinds and groups, and never the notes
  ([llm/timeline.py](../quiz/llm/timeline.py)). The prompt asks to leave out what is not certain, such as a name that
  could be two people.
- **Not looked up:** a person who has years under another kind, such as when they lived but not when they ruled.
- **Checked by the app:** a name that was asked, years that are whole numbers, not centuries, with "BC", "AD" or "BC to
  AD", an end that is not before the start, an `http` or `https` address that is exactly one of the pages the search
  found, and words of that page, given by the model, that have every year. The app can't check those words against the
  page, so it neither saves nor shows them. They are asked so that a model does not put just any page next to years it
  knows itself. The prompt also asks for museums, universities, encyclopedias and journals first, and never a shop, a
  blog or a forum. The app writes the words for the time itself, in one style: "1553 - 1554", "c 2000 - 1900 BC",
  "63 BC - 14 AD", and "from 1952" without an end. "AD" is written where the years start before Christ or before 1000,
  as "98 - 117" alone can be misread. When a time of the notes on the timeline says "BCE" or "CE", the app writes those.
  A thing of which a page only gives a century stays without a year.
- **Never twice:** a name that was looked up without a result is remembered, also when later notes name it again. A
  failed search is not a result: the panel says why, the button stays, and nothing is repeated by itself. What was
  looked up is remembered with the notes, so after deleting them and adding them again the names are looked up again.
- **The notes go first:** a thing that has a year of the notes never gets one of the internet, also when those notes come
  later. A card made before keeps what it has.
- **A question with such a year** has `Card.ai_chosen`. It is marked "* AI-chosen", also while it is asked, and after the
  answer it shows the link at that year and "* AI-chosen. The years with a link are not from your notes. They can be
  wrong." It is not asked while AI-chosen questions are off. It stays under "Timeline questions" and is not counted as an
  AI-chosen card.
- **Edited by hand:** a time that is changed loses its link, as the page does not say it, and a card with no link left
  is no longer AI-chosen. A changed name keeps the link.

#### Questions about two topics

When two topics are marked as History or Philosophy and have a timeline, the app also asks about both, without a model.
Say one topic is about England and one about France. There are two sorts:

- **"What came first?"** is a `timeline_order` card with two things of each topic. The places are 1 to 4, and each name
  says which topic it is from: "Charlemagne (France)", "Alfred (England)". The times come after the answer. People,
  events and empires may be mixed, because each must be clearly over before the next begins: at least 10 years before,
  where "c." and a time before 1000 BC count 50 years wider on both sides, and a century whole. Of all such fours, the
  one closest together in time is asked.
- **"Around the same time"** (`same_time`) asks about one thing of one topic, with four choices of one kind from the
  other, which the question names: "France: who ruled around the time of Henry VIII?", "Persia: what happened around the
  time of “The Battle of Marathon”?", "Rome: which empire or age was there around the time of “The Han dynasty”?". It
  does not have to be literally at the same time, and how far apart is still "around" grows the further back it is:
  - **The right one** shares years with the thing asked about, or is at most 1 year away for every 50 years between the
    start of that thing and the year 2000, and always 10: 10 years from 1500 on, 20 around 1000, 50 around 500 BC and 76
    around 1800 BC. The year is fixed, so that the same notes give the same questions in any year. Of several, a year of
    the notes is taken first, then the closest, which is the one that shares the most years.
  - **A wrong one** is further away than the right one by at least 50 years, and also further away than a right one may
    be at all, both counted as in "clearly over" above. So around 1500 with a right one that shares years it is 50 years
    away, with one 40 years away it is 90, and around 700 BC, where 54 years are still "around", it is more than 54.
  - **Anything in between** is never a choice, and neither is another one that shares years. "c." and years before 1000
    BC are fine, a century can only be a wrong choice, and everything needs a last year. Without three wrong ones there
    is no question.

  After answering you see all five with their years, and the quotes of both topics. It plays like multiple choice.

For both:

- **Made** by the same button, after the questions within the topic, also when nothing has to be read: then it asks no
  model. A tap makes at most two of each sort, with the newest other topic first, so a next tap can have more. The panel
  of a topic with something on its timeline says that these come when a second topic has a timeline, until another one
  has something on it. With "Around the same time" switched off in Settings, a tap makes none of those.
- **Not used:** a thing without a last year (an event of one year has one), a decade, a name that says its own time,
  such as "The crisis of the 14th century", or a century in which it starts or ends, such as "Crisis of the Third
  Century", or a decade, such as "The famine of the 1840s", and a name that is on both timelines, whole or in part, such
  as "Cyrus" and "Cyrus the Great". Such a name counts between two people, or two things that are not people. An event
  or a period is also left out when its name has a word of at least 4 letters from the name of a person on the other
  timeline, as "Xerxes burns Athens" has from "Xerxes I". The person stays. So that an event that lasted does not count
  as over in its first year, its name says that it began when the notes give no more: "The Hundred Years' War begins".
- **Years from the internet** can be used while AI-chosen questions are on, and mark the card. A year of the notes is
  taken before one of them.
- **Nothing twice:** two topics ask a name once in each sort, from either side, removed cards too. In "Around the same
  time" that is the one asked about and the right one; a wrong one can come again. Within one "What came first?" no name
  and no time is there twice. These cards don't count for "Nothing twice" within a topic.
- **A card belongs** to the topic whose button was tapped, under "Timeline questions", marked "with" the other topic. It
  belongs to the newest notes it quotes of each topic (`source_id` and `other_source_id`): "Delete notes" of either
  deletes it, and so does deleting either topic, which the confirmations say. "Regenerate cards" leaves it. A topic whose
  marks you remove gets no new questions with others; the ones there are stay.
- The edit form has the names and times. Changing a name of "Around the same time" changes its choice too.

### Spot the mistake

- Every word of the passage can be tapped, so the size of a button never gives the answer away. Any word of the wrong
  phrase counts as right.
- The passage has at most 60 words.
- The passage can't be edited: it is the card's quote, and an edited one might no longer be in the notes.

### Who or what am I

- A wrong guess reveals the next clue. A wrong guess on the last clue ends the card.
- A guess that equals the answer (ignoring case, accents, punctuation and a leading "the") is right without asking
  the LLM. Otherwise the LLM decides whether it means the same person or thing. A description that fits only the right
  answer counts too, such as "the teacher of Plato" for "Socrates".
- Each clue has its own quote; two clues may share one. No clue may contain the answer, but a quote may. So the quotes
  are only shown when the card is finished, each under its clue.
- The question does not show the topic's title, because the answer can be what the topic is about. The answer page does.

### Compare across topics

- Made when notes are added and another topic already has notes. With only one topic there are none.
- The app picks sections from the two topics that share many uncommon words and lets the LLM write a question. The LLM may
  answer that there is nothing worth comparing.
- At most 2 per upload. If either topic's notes are deleted, the card is deleted too.

### Defend a view

- The question is a debatable view that the user's notes support, for example "Assyria was the first empire in history."
- The objection is one short sentence with something from the notes that seems to go against the user's argument, and
  one short question about it, in everyday words. It does not bring in new facts.

#### Which views are kept

A view can have real quotes and still be a plain fact, be stiff or unclear, or claim more than the notes do.

- The prompt asks for an opinion that the notes give reasons for, in everyday words, which is clear without the notes
  and claims no more than they do. The model first writes down those reasons (`reasons`). This field only makes it
  think: it is never stored or shown, and a card without it is valid.
- A card that passes the app's checks is judged by the LLM in a second request, which gets the section, the view and
  the card's answer as the expected defence. It is saved only when the answer says it is good: clear on its own, in
  plain words, supported by the notes and open to disagreement. So each view costs one extra request. A dropped one is
  logged with the LLM's reason.
- As with puzzles, only new cards from the LLM are judged.

## AI-chosen cards

A card with a fact from the internet, not from the notes. It is made only when the user taps **Generate 5 questions** on
the page of a topic, as often as they like, never by itself. It works when the card maker is Claude, or the mock for the
demo. A [timeline question with a year from the internet](#years-that-the-notes-dont-have) is marked as AI-chosen too,
but is another thing: what follows is about the cards of this button.

How they are made (see also "Questions from the internet" in [docs/ARCHITECTURE.md](ARCHITECTURE.md)):

- One request per tap, with at most 3 searches of the internet. When Claude pauses a long search, the app lets it go on,
  at most 3 times, and the limit of 3 searches holds for all of it together. The request gets the title of the topic and
  all its questions, also removed and left-out ones, and not the notes. Nothing is repeated by itself after a failure or
  a restart. A connection that breaks off is told as one that may still have cost money.
- It asks for two kinds of questions, in this order: basics of the topic that its questions miss, such as where and when
  it was, and facts that show something bigger, such as why something happened or what it changed. It asks for no trivia,
  and for fewer cards rather than weak ones. The app does not check this.
- At most 5 new cards. A question the topic has already, apart from case and punctuation, is not saved.
- They are saved together at the end, in the special source of the topic, and are asked like other new cards: in random
  order.
- A search that worked and gave nothing new makes the button grey, until new cards are made from notes of the topic. Not
  when the check refused any question of it. A failed search never does: no pages found, no answer after the last search,
  or every question refused by the check, counts as a failure.
- The button is also grey, with the reason, when the card maker can't search, when AI-chosen questions or "Multiple
  choice" are switched off, while cards are being made from notes of the topic, and when the topic has no questions at
  all.

What such a card is:

- It is always a multiple-choice card. So another right answer that is not among the choices does no harm, and what is
  typed is never judged against something that is not in the notes.
- It has no quote: `Card.ai_chosen` is true, `Card.source_quote` is empty, `Card.explanation` says why the fact
  matters, and `Card.web_url` and `Card.web_title` are the page it is from. All other cards still need a quote from
  the notes.
- The app checks each one itself: a question, four different choices with the answer among them, an explanation, and an
  `http` or `https` address that is exactly one of the pages the search of this same answer found. The title comes from
  the search, not from the model.
- It is marked "* AI-chosen" after the topic above the question and the answer and in the history, and after the type in
  the lists of cards on the topic page. There the AI-chosen cards have a section of their own, the newest first.
- Where another answer shows the quote, it shows the explanation, "Source:" with the title of the page as a link and the
  host name (without a title the host name is the link), and "* AI-chosen. This is not from your notes: the model found it
  on the internet. It can be wrong." The question itself has no link. In the history the folded part is then called
  "Right answer", not "Right answer and your notes".
- "Remove card" and **Remove** throw it out, as for every card. An edited one keeps its mark and link, and the
  explanation can't be edited. A timeline question is different: a time that is edited
  [loses its link](#years-that-the-notes-dont-have).
- **Settings** has a switch for them, on at first, also for settings saved before. When it is off, they are not asked.
  They keep their schedule and come back when it is on again. With "Multiple choice" switched off they are not asked
  either, and the button is grey.

## Storage

`quiz/models.py`:

- `Card.content`: JSON, null for `multiple_choice`, `free_text` and `defend_view`. Its shape depends on the kind.
- `Card.other_source_id`: the second note source of a card about two topics, a comparison or a question between
  timelines; null for all others.
- `Card.set_aside`: true for a card that was left out while cards were made and not put back. It is not `suspended`,
  which is what **Remove** does. `Card.is_active`, and `ACTIVE_CARDS` for queries, mean neither of the two.
- `Card.other_answer`: for a card left out because of its question, the answer that may be right too. It comes from the
  model's own knowledge. Empty for a small detail, so there is no column for the reason.
- `Card.choices`: the four of `multiple_choice`, and of `same_time`, where they are the names in its content.
- `Card.answer`: for the six item types (order, match, timeline, same time, sort, spot) a readable solution made from `content`.
- `Card.source_quote`: for types with several items, their quotes joined by line breaks. For spot the mistake, the
  passage. Empty only for an AI-chosen card.
- `Card.ai_chosen`, `Card.explanation`, `Card.web_url` and `Card.web_title`: see "AI-chosen cards". A timeline question
  with a year from the internet has `ai_chosen` too, with the links in its `content`, and the other three empty.
- `TimelineEntry.web_url` and `web_title`: the page of years that are not from the notes. `TimelineEntry.looked_up`: its
  years were asked of a search. `Topic.years_error`: why the last search failed.
- `NoteSource.ai_chosen`: the one source of a topic that holds its AI-chosen cards and is not notes, so `Topic.notes`
  leaves it out. It is made at the first search, and its `status` and `error` are those of the last one.
  `NoteSource.nothing_left`: for that source, that the last search found nothing new.
- `Preferences.ai_chosen_on`: the switch for them on the settings page.
- `Review.answer_text`: what the user answered, as the history shows it, without a template of the type.
- `Review.feedback`: what the LLM said about a typed answer; otherwise empty.

`quiz/migrations.py`, called by `init_db()`, brings an existing database up to date. First, before missing tables are
created, a database that still says "book" is converted to "topic" (`compare_books` becomes `compare_topics`, also in the
switched off types). Then missing tables and columns are added, such as `Review.feedback`, and `flashcard` cards become
`free_text`. Running it again changes nothing. A change to the tables, or to rows that are there, also raises
`DATABASE_VERSION` there, so that the database is copied before the update.

## How to add a question type

1. Add its name to `Kind` in `quiz/question_types/kinds.py`.
2. Write `quiz/question_types/<name>.py`. Copy the type that looks most like it. Start from `PlacementQuestion` when things
   are put in places, from `TypedQuestion` when the user types the answer, and otherwise from `QuestionType`.
3. Add the class to the list in `quiz/question_types/registry.py`. The app and the tests now stop with a message when the
   class has no name, no label, or not all methods of `PlacementQuestion`. They can't name what the next steps add: until
   those are done, some tests fail with a less clear message.
4. Write `templates/questions/<name>.html` and `templates/answers/<name>.html` in `quiz/web/`. Both
   get the `card`. The question also gets what `first_step()` returns, and the answer what the route adds. A name that is
   not there is an error.
5. Does it have a prompt of its own? Then add a rule for the demo in `quiz/llm/mock_cards.py`, and an example of what the
   model answers to `SPECIAL_CARDS` in `tests/raw_cards.py`. Should the LLM also judge its cards? Then give the class a
   `puzzle_check` and a `puzzle_text`.
6. Does it store something? Then add an example to `CONTENT_EXAMPLES` in `tests/factories.py`.
7. How is it answered?
   - By putting things in places: nothing to do.
   - With a text that is graded like free text: add the class to `must_be` in `/quiz/grade`
     (`quiz/web/routes/typed_answers.py`). Without it the answer is refused, and no test notices.
   - In a new way: add a route in `quiz/web/routes/`.

   The answer text it saves must be readable on its own: the history shows it as it is. When the question and that
   answer don't say what was asked, such as the clues of "Who am I?", show it in `templates/asked/<name>.html`.
   The lists of cards on the topic page show that file too, between the question and the answer. Their search looks for
   words in the question, the answer, `editable_texts()` and `fixed_texts()`.
8. Update the tests with a fixed list of types: `tests/test_kinds.py`, `tests/test_question_types.py` and, for a type that
   the demo can make from one sentence, `tests/test_llm_mock.py`.
9. Describe it above, in "The types", and play it once in the demo.

## Interfaces

### `quiz/question_types/kinds.py` (core)

`Kind` has the values of `Card.kind`, in the order the settings page shows them. Which types behave alike follows from
their classes; the labels, the long types and the special types are in `quiz/question_types/registry.py`:

```python
class Kind(StrEnum)                                            # MULTIPLE_CHOICE = "multiple_choice", ...
```

### `quiz/question_types/` (core)

One file per type. A question type is a class, and an object of it is the content of one card. These are Pydantic
models for `Card.content`, which also check that the content makes sense:

```python
class Event(BaseModel): text: str; quote: str; when: str | None    # when: only for a new card, never stored
class OrderEvents(PlacementQuestion): events: list[Event]      # 3-5, in the right order, all different

class Pair(BaseModel): left: str; right: str; quote: str
class MatchPairs(PlacementQuestion): pairs: list[Pair]         # 3-5, no text used twice on a side

class TimedThing(BaseModel):
    name: str; when: str; quote: str; web_url: str = ""; web_title: str = ""
    topic_title: str = ""                                      # only in a card about two topics
class TimelineOrder(PlacementQuestion):
    things: list[TimedThing]                                   # 3-5, in order of time, names and whens all differ
    shows_years: bool = True                                   # False for "What came first?": the places are 1 to 4
class SameTime(QuestionType):                                  # the four choices differ
    asked: TimedThing; right: TimedThing; wrong: list[TimedThing]  # 3

class Statement(BaseModel): text: str; group: str; quote: str
class SortGroups(PlacementQuestion):
    groups: list[str]                                          # 2-3, all different
    statements: list[Statement]                                # 4-6, all different, every group used at least once

class SpotMistake(QuestionType):
    passage: str                                               # as in the notes, at most 60 words
    original_phrase: str                                       # occurs exactly once in the passage, as whole words
    wrong_phrase: str                                          # takes its place, differs from it

class Clue(BaseModel): text: str; quote: str
class WhoAmI(TypedQuestion): clues: list[Clue]                 # 3-4, from hard to easy, all texts different
class CompareTopics(TypedQuestion): other_quote: str

class MultipleChoice(QuestionType)                             # these three have no fields: their column stays empty
class FreeText(TypedQuestion)
class DefendView(TypedQuestion)
```

What every type has (`base.py`). A type only describes what is extra compared to a normal card, which has its question,
answer and quote in columns of its own. Each method is a question the app asks about a card, and the default answer is
"nothing special". So `FreeText`, the normal card, has no methods of its own:

```python
class QuestionType(BaseModel):
    kind: ClassVar[Kind]                                       # these two are required
    label: ClassVar[str]                                       # the name on the pages
    standard_question: ClassVar[str] = ""                      # for a type that always asks the same
    special_prompt: ClassVar[CardPrompt | None] = None         # for a type made one card at a time
    puzzle_check: ClassVar[PuzzleCheckPrompt | None] = None    # order, match, sort, defend: the LLM judges a new card
    is_long: ClassVar[bool] = False                            # at most one a day, as the last card
    from_timeline: ClassVar[bool] = False                      # timeline: listed apart, and Regenerate leaves it
    hides_topic_title: ClassVar[bool] = False                  # who_am_i: the title only comes with the answer

    def quotes(self) -> list[str]                              # quotes that must be in the card's own notes
                                                               # empty when the only one is Card.source_quote
    def with_quotes(self, quotes: list[str]) -> Self           # a copy with these, one for every one of quotes()
    def other_quotes(self) -> list[str]                        # quotes that must be in a second topic's notes:
                                                               # compare_topics
    def with_other_quotes(self, quotes: list[str]) -> Self     # like with_quotes, for other_quotes()
    def solution(self) -> str | None                           # the readable solution for Card.answer, one line per
                                                               # item; None when the card has an answer of its own
    def problem_in_new_card(self, answer: str, section: str, other_section: str) -> str
                                                               # why a card from the LLM or a file is dropped, or ""
    def puzzle_text(self, answer: str) -> str                  # the card without its question, for puzzle_check
    def web_sources(self) -> dict[str, WebPage]                # by their text, the parts of the answer that are from
                                                               # the internet: timeline, a time
    def choices(self) -> list[str] | None                      # for Card.choices, when the content gives them:
                                                               # same_time
    def dated_lines(self) -> list[str]                         # shown after answering: same_time, when all five were
    def editable_texts(self) -> dict[str, str]                 # field label -> text, for the edit form
    def with_texts(self, texts: dict[str, str]) -> Self        # a copy with these texts, one for every label
    def fixed_texts(self) -> dict[str, str]                    # label -> text the edit form only shows
    def problem_after_edit(self, answer: str) -> str           # why the edit form can't save it, or ""
    def first_step(self, card) -> dict                         # what its question template needs besides the card,
                                                               # before anything was answered

class TypedQuestion(QuestionType)                              # the user types and rates the answer; the app rates the others
    def quotes_for_grading(self, card) -> str                  # for the LLM in /quiz/grade: free text gets
                                                               # Card.source_quote, compare_topics the quotes of
                                                               # both topics with titles
class PlacementQuestion(QuestionType)                          # placement.py: order, match, timeline and sort

def first_problem(error: ValidationError) -> str               # what is wrong with a content, in plain words
```

`registry.py` lists the classes in the order of the settings page. It checks at the start that each has a `kind`, a
`label` and every method its base leaves open, and names all that are missing:

```python
QUESTION_TYPES: list[type[QuestionType]]
TYPES_BY_KIND: dict[str, type[QuestionType]]
KIND_LABELS: dict[str, str]
LONG_KINDS = [compare_topics, defend_view]
TIMELINE_KINDS = [timeline_order, same_time]                   # the types with from_timeline
SPECIAL_PROMPTS: dict[str, CardPrompt]                         # only the types with a special_prompt: order_events,
                                                               # match_pairs, sort_groups, spot_mistake, who_am_i,
                                                               # defend_view; the order in which sections get them
SPECIAL_KINDS: list[str]                                       # the kinds in SPECIAL_PROMPTS
PUZZLE_CHECKS: dict[str, PuzzleCheckPrompt]                    # only the types with a puzzle_check: order_events,
                                                               # match_pairs, sort_groups, defend_view
def load_content(card) -> QuestionType                         # an object for every kind, never None
```

What is checked later, because it needs the notes or the answer, or only holds for new cards:

| Type | `problem_in_new_card`: cards from the LLM or a file | `problem_after_edit`: the edit form |
|---|---|---|
| `spot_mistake` | the passage is not word for word in the notes | - |
| `who_am_i` | a clue contains the answer | the same |
| `sort_groups` | a statement contains the name of a group | - |
| `match_pairs` | a match contains the name of an item, its own or another one | - |
| `timeline_order`, `same_time` | -, as the app makes them from the timeline | - |
| `order_events` | the notes don't say a `when`, or two events have the same date (both explained under "Which puzzles are kept") | - |

In the edit form the user may write anything, except a clue with the answer. `WhoAmI.reveals_answer(answer)` says whether
a clue's text has it; the quotes of the clues may. The answer is not part of the content, so both methods get it.

These checks must stay out of the model validator: they only hold for new cards. Cards edited that way would no longer
load, and `order_events` needs the notes. An event without a `when` is not checked for it.

"All different" and "differs from it" compare texts with `simplified_text` from `quiz/notes/texts.py`, which ignores case,
accents, punctuation and a leading "the". The models put every text on one line.

### `quiz/question_types/placement.py` (core)

Order, match, timeline and sort put choices in places. A place is a position in the order, an item to match, a time or
a statement to sort; a choice is the event, the match, the name or the group put there. `placements[place] == choice`,
both as indexes:

- order: position -> index of the event in `content.events`
- match: index of the pair -> index of the pair whose right side was chosen
- timeline: index of the thing -> index of the thing whose name was chosen
- sort: index of the statement -> index of the group

A new type like these fills in the seven abstract methods of `PlacementQuestion`; the rest is written once:

```python
NOT_PLACED = -1

class PlacementQuestion(QuestionType):
    # abstract: quotes() (one per place), with_quotes(), editable_texts(), with_texts()
    def place_texts(self) -> list[str]                         # abstract
    def choice_texts(self) -> list[str]                        # abstract
    def right_placements(self) -> list[int]                    # abstract: per place, the index of the right choice

    choices_can_repeat: ClassVar[bool] = False                 # sort: True, and the places are shuffled instead
    emptied_place_is_next: ClassVar[bool] = False              # match and timeline: True
    def web_page_of_place(self, place: int) -> WebPage | None  # timeline: the page of a time from the internet
    def answer_line(self, place: str, choice: str) -> str      # "Ashur → the first capital"; order has its own
    def solution(self) -> str                                  # one answer_line per place; sort has its own
    def answer_text(self, placements: list[int]) -> str        # the given answer, to save with the review
    def check_placements(self, placements: list[int]) -> list[bool]     # only for complete placements
    def require_possible_placements(self, placements: list[int]) -> None    # places may still be empty
    def first_step(self, card) -> dict                         # what the page shows before anything was placed
    def step(self, card, puzzle: PuzzleState, active_place: int | None = None) -> dict

def restore_puzzle(question, placements, first_try) -> PuzzleState     # the state the page sent
def after_move(puzzle, place: int, choice: int) -> PuzzleState
def second_try(puzzle) -> PuzzleState                          # what was right stays in place
def solved_items(puzzle) -> list[SolvedItem]                   # the solution line by line, for the answer page
def shuffled_order(count: int, seed: str) -> list[int]         # same seed, same order; never 0, 1, 2, ...
```

`check_placements`, `require_possible_placements`, `restore_puzzle` and `after_move` raise ValueError for values that
can't come from the page itself. That includes `NOT_PLACED`, which `check_placements` does not accept.

### `quiz/question_types/one_retry.py` (core)

The rating of order, match, timeline, sort and spot the mistake:

```python
def puzzle_rating(attempt: int, all_right: bool) -> int | None  # attempt is 1 or 2. None: offer the retry
```

It raises ValueError for any other attempt.

### Steps and answers of the other types (core)

What free text, spot the mistake, who am I and defend a view add. The dicts they return are the values of their
question template.

```python
# free_text.py
class AnswerCheck: good: bool; answers: bool; not_asked: str   # also can_be_shortened and problem (for the log)
def check_answer(provider, question: str, answer: str) -> AnswerCheck
def shorten_answer(provider, question: str, answer: str, not_asked: str) -> str | None   # None: keep the answer

# spot_mistake.py
class SpotMistake(QuestionType):
    def step(self, first_tap: int | None = None) -> dict       # first_tap: the word tapped wrongly on the first try
    def passage_words(self) -> list[PassageWord]               # PassageWord(text, is_wrong), with the wrong phrase
    def passage_parts(self) -> tuple[str, str, str]            # as in the notes: before the right phrase, it, after
def without_punctuation(word: str) -> str                      # to name a tapped word

# who_am_i.py
class WhoAmI(TypedQuestion):
    def step(self, clues_shown: int, wrong_guess: str = "", notice: str = "") -> dict
    def clue_rating(self, clues_shown: int) -> int             # for a right guess
def is_right_guess(provider, answer: str, guess: str) -> bool

# defend_view.py
def argument_step(notice: str = "") -> dict                    # round one
def reply_step(argument: str, objection: str, notice: str = "") -> dict
class Debate: argument: str; objection: str = ""; reply: str = ""      # as_text() is saved with the review
def notes_for_debate(card) -> str                              # the section of the notes the view comes from
def raise_objection(provider, view: str, notes: str, argument: str) -> str
def judge_debate(provider, view, notes, expected_argument, argument, objection, reply) -> Grade
```

`clue_rating` raises ValueError for values that can't come from the page itself. `check_answer`, `shorten_answer`,
`is_right_guess`, `raise_objection` and `judge_debate` raise LLMError when the model can't be reached or gives no
usable answer. For `check_answer` anything but a clear yes is a no.

The templates of match pairs and timeline share their form, `partials/match_places.html`, and give it their own words.

### `quiz/timeline.py` and `quiz/time_words.py` (core)

The rules of the timeline, without database or model:

```python
def checked_entry(thing: object, notes: str) -> TimelineEntry  # a thing as the model wrote it; UnusableThingError
def merged_entries(entries) -> list[TimelineEntry]             # each once, in order of time, without a year last
def things_to_look_up(entries) -> list[TimelineEntry]          # without a year and never looked up
def looked_up_years(thing: dict, kind: str) -> Years           # as a search found them; UnusableThingError
def copy_lookups(entries, looked_up) -> None                   # what was looked up for a thing, onto its other entries
def uses_common_era(entries) -> bool                           # a time of the notes says "BCE" or "CE"
def comes_before(first, second) -> bool                        # clearly: neither is inside the other
def is_clearly_over_before(first, second, both_are_about=False, years_between=10) -> bool   # also across two books
def in_clear_order(entries) -> list[TimelineEntry]             # those of which every two have a clear order
def groups_of(entries) -> list[list[TimelineEntry]]            # the things of each question, of those that can be asked

# time_words.py: what the words of a time mean
def numbers_meant(words: str) -> set[int]                      # "1914-18" means 1914 and 1918
def names_a_decade(words: str) -> bool                         # "the 1840s"
def ordinals_in(words: str) -> set[int]                        # "the 5th century"
def written_era(words: str) -> str | None                      # "BC", "AD", "BC to AD" or None
def says_common_era(words: str) -> bool                        # "BCE" or "CE"
def number_follows_era(words: str) -> bool                     # "from 27 BC to 14"
def numbers_of_a_stretch(words: str) -> set[int]               # 200 in "200 years later"
def words_for_years(start, end, era, precision) -> str         # "c 1808 - 1776 BC", for years from the internet
def in_common_era_words(words: str) -> str                     # those words with "BCE" and "CE"
def first_and_last_year(number, sign, precision) -> tuple[int, int]
```

`entries` of `things_to_look_up`, `in_clear_order` and `groups_of` are in the order they were read.

### `quiz/timeline_between_topics.py` (core)

The rules of the questions about two topics, without database or model:

```python
def things_for_both(entries, entries_of_other) -> list[TimelineEntry]   # of `entries`, those that can be asked with them
def closest_four(things, other_things) -> list[TimelineEntry]           # for "What came first?", or []
def same_time_choices(asked, may_be_right, others) -> list[TimelineEntry]  # the right one, then three wrong ones, or []
```

### `quiz/generation/timeline.py` (core)

```python
class NewTimelineCard: notes: NoteSource; card: GeneratedCard; other_notes: NoteSource | None
def new_timeline_cards(db, topic) -> list[NewTimelineCard]     # within the topic, then about it and another one
def questions_about(topic_title, entries, cards, ai_chosen_on=True) -> list[tuple[list[TimelineEntry], GeneratedCard]]
                                                               # those that `cards` don't ask yet, no database;
                                                               # also for scripts/eval_generation.py --timeline
```

### `quiz/cards/checks.py` (core)

```python
@dataclass
class GeneratedCard:                                           # kind, question, answer, source_quote,
                                                               # choices: list[str] | None,
                                                               # content: dict | None = None, ai_chosen = False
def validate_generated_card(raw_card, section, other_section="") -> CardCheck  # every kind
@dataclass
class AiChosenCard:                                            # question, answer, choices, explanation,
                                                               # web_url, web_title
def validate_ai_chosen_card(raw_card, page_titles) -> AiChosenCard             # raises InvalidCardError
def problem_with_page(web_url, page_titles) -> str                             # why it can't be a link, or ""
```

- Every quote is checked against the notes: `quotes()` or `source_quote` against the section, and `other_quotes()`
  against the second topic's section. Then the type is asked for its `problem_in_new_card`. One bad quote drops the whole
  card. The passage of `spot_mistake` must be in the notes word for word, because any other difference would be a second
  mistake.
- The card stores what `passage_quoted` gives for each quote, so never a word the model changed. It is the quote itself
  when the words are those of the notes, also when the notes only break one at the end of a line. Otherwise it is the
  whole sentences of the notes that the quote comes from. A sentence ends after `.`, `!` or `?`, at a blank line, and
  before a list item or a heading.
- A card that shows its own answer is dropped: a clue with the answer in it, a statement with the name of a group, or a
  match with the name of an item.
- The four options of `multiple_choice` are checked here, not by the type: they are not part of its content. The
  answer of the card is the text of the option it means (see "Multiple choice and free text"). The edit form is
  stricter: there the answer must be exactly one of the options.

### `quiz/cards/editing.py` (core)

```python
@dataclass
class CardEdit: question: str; answer: str; choices: list[str]; texts: dict[str, str]   # as typed in the edit form
def card_edit_from(card) -> CardEdit
def update_card(db, card, edit: CardEdit) -> None              # raises CardEditError with a message for the user

def with_edited_texts(content, texts: dict[str, str]) -> QuestionType   # raises ValueError fit to show the user
```

The type says which texts can be changed. Quotes can't, and that includes the passage of `spot_mistake`, which is the
quote of its card: it is one of the `fixed_texts`. A label that is missing keeps its text, and an empty text is refused
before the type gets the texts.

### `quiz/generation/comparisons.py` (core)

```python
def find_sections_to_compare(db: Session, topic_id: int) -> list[OtherSection]
def most_related_sections(sections: list[str], other_sections: list[str]) -> tuple[str, str] | None
```

`find_sections_to_compare` gives the sections of all other topics that were not yet compared with this topic, each as
`OtherSection(text, source_key, topic_title)`.

`most_related_sections` scores pairs by the uncommon words they share. None when nothing meaningful is shared.

### `quiz/sessions.py` (core)

`build_daily_session(db, now, size, switched_off_kinds, ai_chosen_on, randomness=None)` leaves out the types switched
off on the settings page, and the AI-chosen cards while those are off. It returns at most one long card (`LONG_KINDS` in
`quiz/question_types/registry.py`), as the last one, and none when a long card was already answered on the same quiz
day. A long card counts toward `size`. When there is one to ask (due ones first, then new ones), the last place is kept
for it, so there is a long question every day for as long as there are any.

The most urgent cards come first: due cards, those due longest first, and then new cards. Cards that are equally urgent
come in random order: those due on the same quiz day, whatever their times of day, and all new cards, from all topics,
AI-chosen or not. The long card is chosen in the same way. `randomness`, a `random.Random`, draws that order, so a test
can fix it. Without one every call draws anew: only the number of cards is then the same from call to call, which is all
the home page takes from its own draw. A quiz keeps what was drawn when it started.

A card reviewed before is due when its due time falls on the current quiz day or earlier, and it was not answered on
that day yet (see "Ratings and when a card comes back"). One function says when a card comes back, in quiz days from
today and at least 1:

```python
def quiz_days_until(due, now) -> int                           # for the due time a card has
```

### `quiz/daily_quiz.py` (core)

There is one quiz a day, a `DailyQuiz` row, and every device is in it. Its list of cards is fixed when it starts. After
a finished quiz, an extra round can take its place. It never has a card that was already answered on that quiz day, and
no long card when one was answered. Cards that were removed, set aside or deleted meanwhile are skipped. These
functions change rows but do not commit:

```python
def todays_quiz(db, today) -> DailyQuiz | None
def start_quiz(db, now) -> DailyQuiz | None                    # the one in progress, or a new one; None without cards.
                                                               # IntegrityError when another device saved today's
                                                               # first quiz at the same moment
def choose_card_ids(db, now) -> list[int]                      # build_daily_session with the settings
def current_card(db, quiz) -> Card | None                      # skips removed, set aside and deleted cards; None when done
def is_being_asked(db, card_id, today) -> bool                 # the current card of today's unfinished quiz;
                                                               # does not move the quiz on
def answer_current_card(db, quiz, rating, answer_text, now, feedback="") -> None
def go_to_next_card(db, quiz) -> None                          # after the last card the day counts toward the streak
```

### `quiz/llm/` (LLM layer)

A card prompt is a `CardPrompt`: instructions, an example and a schema. The prompt of a special type is its
`special_prompt`, and `COMPARISON_PROMPT` is in `quiz/question_types/compare_topics.py`. `card_prompts.py` has
`CardPrompt`, the rules all card prompts share, and `GENERATION_PROMPT` for multiple choice and free text.
`answer_prompts.py` has the prompt that grades a typed answer; the prompts that check and shorten a free-text card, check a
guess and run the debate are with their type. `puzzle_checks.py` has what all puzzle checks share; what one of them
asks is its type's `puzzle_check`, instructions and a schema with the verdict `good` last.

```python
# card_requests.py
def generate_cards(provider, topic_title, section, previous_section="") -> Iterator[list[GeneratedCard]]
                                                               # multiple_choice and free_text, in lists of
                                                               # cards that are ready to save
def generate_special_card(provider, kind, topic_title, section) -> GeneratedCard | None
def generate_comparison(provider, topic_title, section, other_topic_title, other_section) -> GeneratedCard | None
def checked_free_text_card(provider, raw_card: dict, section) -> GeneratedCard | None
                                                               # a free-text card made apart from the others,
                                                               # after the same checks

# importance.py
def find_minor_cards(provider, topic_title, cards: list[GeneratedCard]) -> dict[int, str]
                                                               # the positions in `cards` of the small details,
                                                               # each with the model's reason
# fairness.py
def find_other_answers(card_maker, topic_title, cards: list[GeneratedCard]) -> dict[int, str]
                                                               # position -> another answer that may be right too
def check_question(card_maker, answer_checker, topic_title, section, card, other_answer) -> QuestionCheck
                                                               # steps 2 to 5 for one suspected card.
                                                               # QuestionCheck(rewritten_card, other_answer):
                                                               # with neither the card is fair as it is

# numbered_cards.py: what importance.py and fairness.py share
def cards_user_prompt(topic_title, cards: list[GeneratedCard]) -> str
def items_by_position(response: dict, card_count) -> dict[int, dict]
                                                               # LLMError: wrong form, number or double

# puzzle_checks.py
def check_puzzle(provider, prompt: PuzzleCheckPrompt, question, puzzle, section) -> Verdict    # Verdict(good, reason)

# grading.py
def grade_answer(provider, question, expected_answer, source_quote, user_answer) -> Grade
                                                               # also used for compare_topics. Grade(verdict, feedback):
                                                               # "correct", "partial" or "wrong", with
                                                               # suggested_rating Good, Hard or Again

# ai_chosen.py
def suggest_cards(searcher, topic_title, known_questions, count) -> Suggestions
                                                               # one search, Suggestions(cards, any_refused)
                                                               # with at most `count` complete cards;
                                                               # LLMError also when every card was refused

# base.py: only Claude and the mock have it, see Settings.can_search_the_web()
class WebSearcher:
    def search_and_complete_json(system, user, schema) -> SearchedAnswer(answer, page_titles)
```

A raw card, as the LLM returns it and as `scripts/import_cards.py` reads it. Fields that a kind does not need may be left
out:

```python
{"kind": ..., "question": ..., "answer": ..., "choices": [...], "content": {...}, "source_quote": ...}
```

- `content` has the shape of the kind's class in `quiz/question_types/`. `multiple_choice`, `free_text` and
  `defend_view` have none.
- order, match, timeline, sort and spot need no `answer` and `source_quote`: both are made from `content`. `who_am_i` needs
  an `answer`, but its `source_quote` is made from the clues.
- `spot_mistake` and `who_am_i` need no `question`: they get a standard one.
- The LLM answers every card request with `{"cards": [raw card, ...]}`. For special cards and comparisons the app fills in
  `kind` itself. The other answers are `{"verdict": ..., "feedback": ...}` for `grade_answer` and `judge_debate`,
  `{"same": true}` for `is_right_guess`, `{"objection": ...}` for `raise_objection`,
  `{"not_asked": ..., "answers": true, "good": true}` for `check_answer`, `{"answer": ...}` for `shorten_answer`,
  `{..., "reason": ..., "good": true}` for `check_puzzle` and
  `{"cards": [{"number": "1", "reason": ..., "rating": "2"}]}` for `find_minor_cards`,
  `{"cards": [{"number": "1", "other_answer": ..., "unfair": false}]}` for `find_other_answers` and
  `{"possible": true, "question": ..., "answer": ..., "source_quote": ...}` for the rewrite in `check_question`.
- The raw cards of the three puzzles may have `items_are` and `matches_are` (match), `groups_are` (sort), and a `when`
  per event (order). Those of `defend_view` may have `reasons`. Of these the app only reads `when`, to check it.

How the functions behave:

- One LLM call makes one kind of special card, with a schema for just that kind. Small local models do much better with
  short, focused requests than with one schema that covers everything.
- `generate_cards` first yields the cards that need no more calls. Then, for every free-text card that passed the
  checks, it calls `check_answer`, and `shorten_answer` when the answer only holds something extra. It yields `[card]`,
  with the shorter answer where there is a clean cut, or `[]` when the card is dropped. An LLMError in either call is passed on,
  after what was ready before it has been yielded.
- For order, match, sort and defend a view, `generate_special_card` makes a second call, `check_puzzle`, when the card
  passed the checks. It gives None unless `good` is exactly true. An LLMError there is passed on, so the card is not
  saved.
- "Nothing suitable in this section" is a normal answer (an empty list), not an error.
- `find_minor_cards` sends the cards as numbered lines. Only a card whose `rating` is the text `"1"` is minor, so a
  card the answer skips is not. A number that is no card on the list, or comes twice, means the numbering can't be
  trusted: then, and for an answer of another form, it raises LLMError and no card is set aside.
- `find_other_answers` reads the numbers in the same way. Only a card whose `unfair` is exactly true and whose
  `other_answer` is not blank or "none" (any case, with or without a full stop) is suspected.
- `check_question` knows nothing of the database. It asks the answer checker only for the grades and the card maker for
  all the rest, and passes an LLMError on. It logs at info level why there was no rewrite, starting with "No fair
  question".
- Blank messages never reach the LLM. A blank guess is not right, a debate with a blank argument or a blank reply is
  judged wrong, and `raise_objection` answers a blank argument with a fixed request to make a case.
- `MockProvider` supports every request, so the whole app can be tried without an LLM.

### `quiz/generation/job.py` (core)

For each section: `generate_cards`, which also gets the section before it, then `find_minor_cards` for the cards it
saved, then `find_other_answers` and `check_question` for the free-text cards that stay, then one special card, taking
the next kind from `SPECIAL_KINDS` each time. The first kind depends on the id of
the note source, so that several short notes don't all get the same kind. After the last section: up to 2 comparisons
with sections from other topics.

- Cards are saved as soon as they are ready, so a failing call never loses the cards saved before it. A free-text
  card, a puzzle or a view is ready only after its check. A card that the check refuses drops only that card. When the
  request for that check fails (the model gives no answer), that card is lost, and for a free-text card also the
  section's free-text cards still to be checked. A section counts as done after its last call.
  All sections done but still generating means that comparisons are being made.
- The small details are set aside only after all normal cards of the section are saved, so a crash in between loses
  nothing. A failed `find_minor_cards` is only logged. Notes of which every card was left out are done, not failed.
- `run_generation` and `start_generation` take two functions: one gives the card maker, the other the answer checker.
  Both are needed, so that no card is sent to a model that was not chosen for it.
- `cards_are_being_made()` says whether such a thread is running, also for notes that were deleted meanwhile. A backup is
  not restored then. `thread_is_running(key)` asks for one of them.
- `add_timeline_cards(session_factory, topic_id) -> int` saves the new [timeline](#timeline) questions of a topic, under
  one lock for all topics, so that two calls don't make the same one. `timeline_job.py` calls it at the end of every run.
- `check_typed_questions` saves what came of each card right away, with `save_question_check`: it looks whether the notes
  are still there, whether the card is untouched (`is_untouched` in `quiz/library.py`) and not being asked, and writes, all
  in one transaction. No database session is open during a request.
- Notes are recognised by their id and creation time, because SQLite gives the id of deleted notes to new ones.
- A section of another topic that is already in a comparison with this topic is not used again. Regenerating a note source
  also deletes the comparisons that other topics made with it, because the new run makes new ones.
- `make_card(source, generated_card, other_source_id=None)` turns a `GeneratedCard` into a `Card`. A comparison needs
  the id of the second note source.

### `quiz/generation/ai_chosen_job.py` (core)

```python
QUESTIONS_PER_TAP = 5
def start_ai_questions(session_factory, make_searcher, source_id) -> threading.Thread
def run_ai_questions(session_factory, make_searcher, source_id) -> None    # one search, no repeat
def save_ai_questions(session_factory, source_key, suggestions, questions_sent) -> None
```

`source_id` is the special source of the topic, which the caller has marked as started with
`mark_ai_questions_started(db, topic)` and committed. The other functions for these cards are in `quiz/library.py`:
`ai_chosen_source(topic)`, `known_questions(db, topic_id)`, `count_ai_chosen_cards(db, topic_id)` and
`allow_ai_questions_again(topic)`, which the job calls in the transaction that saves cards from notes. `LLMError` is
stored as the source's `error` as it is. The thread is named like those of `job.py`, so `cards_are_being_made()` is
true while it runs. `mark_interrupted_sources_failed` gives a search a message of its own.

### `quiz/generation/timeline_job.py` (core)

```python
def start_timeline(session_factory, make_card_maker, topic_id, can_search=False) -> threading.Thread
def run_timeline(session_factory, make_card_maker, topic_id, can_search=False) -> None
                                                               # reads, looks up once, makes the questions
def years_to_look_up(db, topic, can_search) -> list[TimelineEntry]   # none when there is no search to do
```

`can_search` is `Settings.can_search_the_web()`. The caller has marked the notes with `mark_timeline_reading_started(db,
topic)` in `quiz/library.py` and committed. That the job runs is not saved: `is_running(topic_id)` asks for its thread.
So a caller that must not start it twice starts it under one lock with that question, and after a restart the button is
simply there again.

### `quiz/web/` (web)

- Steps are HTMX round trips that carry their state in hidden form fields (placements, the first try, clues shown, the
  argument, the objection). Nothing is saved until the card is finished. So a question the user is in the middle of stays
  on its device; another one shows it from its start. Values from the form are checked: anything out of range gives a 422,
  never a crash.
- The attempt is not a field of its own: it is the retry when the form has a first try. Which places are locked is worked
  out from that first try, so the form can't claim that something wrong was right.
- Every form sends the card id, and an answer to a card that is not the current one is ignored, also when another device
  answered that card. A form that belongs to another question type gives a 422.
- A route that answers a card gets the current question as a parameter, from `quiz/web/current_question.py`, and starts
  by naming the question types that can send its form. It gets the card's content back:

  ```python
  @router.post("/quiz/next-clue")
  def show_next_clue(question: OpenedQuestion, clues_shown: Annotated[int, Form()]) -> Response:
      content = question.must_be(WhoAmI)
  ```

  FastAPI calls `open_question` for it. The route runs in one transaction, so the review and the progress of the quiz are
  saved together or not at all, and they are saved before the page is sent (`scope="function"`). When the answer is to be
  ignored, `open_question` raises `NotTheCurrentCardError`, the route does not run, and the handler named in
  `quiz/web/app.py` shows the current card.
- `POST /topics/{id}/ai-questions` is the button "Generate 5 questions". It answers with the panel, which asks
  `GET /topics/{id}/ai-questions/progress?cards_before=` every 2 seconds while the search runs: 204 until it is over,
  then the panel. `ai_questions_panel(settings, db, topic, cards_before=None)` in
  `quiz/web/ai_questions.py` works out what the panel shows.
- `POST /topics/{id}/timeline` is the button "Make timeline questions", and `GET
  /topics/{id}/timeline/progress?cards_before=` what its panel asks every 2 seconds, as for AI-chosen questions.
  `timeline_panel(settings, db, topic, cards_before=None)` in `quiz/web/timeline_panel.py` works out what it shows. With
  all notes read, the button is there while there are years to look up, or while `new_timeline_cards` finds questions
  that no card asks. A tap for those starts the same job, which then asks no model, and the next update brings them.
- `GET /topics/{id}/cards/{section}?search=` is what the search field of a section of cards asks for, with `notes`,
  `ai-chosen` or `timeline` as the section: its active cards, or what the search found in it, and for their own places
  its numbers.
  For `notes` also the list of notes and the left-out cards. The sections are in `quiz/web/card_sections.py`.
- `POST /cards/{id}/put-back` puts a left-out or removed card back, and `POST /cards/{id}/remove` removes a card. Both
  answer with nothing but the header `HX-Trigger`, after which every section's field asks for its list. So do the three
  progress requests of the topic page, once there is news (`CARDS_CHANGED` in `quiz/web/helpers.py`): `/progress` for
  notes that are done, `/ai-questions/progress` for the search, and `/timeline/progress` for the timeline questions.
- The edit form (`/cards/{id}/edit`) takes the place of the card's row or, in the quiz, of the card tools. Its `origin`
  field ("topic", "question" or "answer") decides what Save and Cancel put back (see `routes/cards.py`). Cancel asks for
  `GET /cards/{id}?origin=...`, the card as it was before the form opened; an unknown or missing origin gives a 422.
- Each type has a template in `templates/questions/` and one in `templates/answers/`, named after its kind.

| Route | Used by | Fields besides `card_id` |
|---|---|---|
| `/quiz/choose` | multiple choice | `choice` |
| `/quiz/place` | order, match, timeline, sort: one tap | `placements`, `first_try`, `move` ("place:choice", choice -1 takes out) |
| `/quiz/check` | order, match, timeline, sort: Check | `placements`, `first_try` |
| `/quiz/spot` | spot the mistake | `word`, `first_tap` |
| `/quiz/grade` | free text, compare | `answer_text` |
| `/quiz/guess`, `/quiz/next-clue` | who am I | `clues_shown`, `guess` |
| `/quiz/argue`, `/quiz/reply` | defend a view, rounds 1 and 2 | `argument`, `objection`, `reply` |
| `/quiz/dont-know` | all typed questions | what was typed so far, under the names above |
| `/quiz/rate` | all typed questions, at the end: **Next** | `rating`, `answer_text`, `feedback` |

## Using Ollama

- `OLLAMA_URL` in `.env` says where Ollama runs, for both models. [SETUP-LLM.md](SETUP-LLM.md) explains how to connect
  an LLM.
- Connecting fails within 5 seconds when the computer with Ollama is off or asleep, so the quiz falls back to self-rating
  quickly. Waiting for an answer may still take minutes.
- `scripts/check_llm.py` tells in plain words whether the configured LLM works: is it reachable, is the model there, and
  does it return a usable grade for a small built-in example. With two models it checks both, and asks the card maker
  for a card of the example. It never prints the API key.
