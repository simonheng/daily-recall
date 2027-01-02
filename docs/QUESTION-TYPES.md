# Question types

What each question type does, how it is stored, the rules the code keeps, and how to add a new one. How the app works as a
whole is in [ARCHITECTURE.md](ARCHITECTURE.md).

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
- **Edit** and **Remove** work for every type. Both are in the lists of cards on the topic page. A removed card is found there
  with the search, and can be put back, with its answers and schedule. For types with several items, the edit form has one
  field per text. A quote can't be edited.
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
  card stores the choice's text as its answer. The 4 choices must differ by that same comparison. In the edit form the
  answer must be exactly one of the choices.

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

No model writes these cards. The button "Make timeline questions" of a topic marked as History or Philosophy reads its unread
notes for the [timeline](ARCHITECTURE.md#the-timeline), looks up the [years that are
missing](#years-that-the-notes-dont-have), and the app then makes the questions from what is on it
([timeline_questions.py](../quiz/generation/timeline_questions.py)), also when not all notes could be read. With "Place in
time" switched off in Settings, the button is grey and says to switch it on, and nothing is read or searched.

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
- The passage has at most 60 words. It must be in the notes word for word: any other difference would be a second mistake.
- The passage can't be edited: it is the card's quote, and an edited one might no longer be in the notes.

### Who or what am I

- A wrong guess reveals the next clue. A wrong guess on the last clue ends the card.
- A guess that equals the answer (ignoring case, accents, punctuation and a leading "the") is right without asking
  the LLM. Otherwise the LLM decides whether it means the same person or thing. A description that fits only the right
  answer counts too, such as "the teacher of Plato" for "Socrates".
- A card has 3 or 4 clues. Each has its own quote; two clues may share one. No clue may contain the answer, but a quote
  may. So the quotes are only shown when the card is finished, each under its clue.
- The question does not show the topic's title, because the answer can be what the topic is about. The answer page does.

### Compare across topics

- Made when notes are added and another topic already has notes. With only one topic there are none.
- The app picks sections from the two topics that share many uncommon words and lets the LLM write a question. The LLM may
  answer that there is nothing worth comparing.
- At most 2 per upload. If either topic's notes are deleted, the card is deleted too.
- A section of another topic that is already in a comparison with this topic is not used again. "Regenerate cards" also
  deletes the comparisons that other topics made with these notes, because the new run makes new ones.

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
  with a year from the internet has `ai_chosen` too, with the links in its `content`, and the other three empty. So
  `ai_chosen` is the mark on the page, and `Card.is_web_fact`, or `WEB_FACT_CARDS` for queries, means that the whole
  fact is from the internet: only such a card has a `web_url`.
- `TimelineEntry.web_url` and `web_title`: the page of years that are not from the notes. `TimelineEntry.looked_up`: its
  years were asked of a search. `Topic.years_error`: why the last search failed.
- `NoteSource.ai_chosen`: the one source of a topic that holds its AI-chosen cards and is not notes, so `Topic.notes`
  leaves it out. It is made at the first search, and its `status` and `error` are those of the last one.
  `NoteSource.nothing_left`: for that source, that the last search found nothing new.
- `Preferences.ai_chosen_on`: the switch for them on the settings page.
- `Review.answer_text`: what the user answered, as the history shows it, without a template of the type.
- `Review.feedback`: what the LLM said about a typed answer; otherwise empty.

`quiz/migrations.py`, called by `init_db()`, brings an existing database up to date: it creates missing tables and
columns, such as `Review.feedback`. Running it again changes nothing. A change to the tables, or to rows that are there,
also raises `DATABASE_VERSION` there, so that the database is copied before the update.

## The JSON of a card

The model writes a new card as JSON, and `scripts/import_cards.py` reads the same form:

```json
{"kind": "...", "question": "...", "answer": "...", "choices": ["..."], "content": {}, "source_quote": "..."}
```

- A model answers every request for cards with `{"cards": [...]}`. When it was asked for just one kind, the app fills in the
  `kind` itself.
- `content` has the fields of the kind's class in `quiz/question_types/`. Where a model writes the kind, its prompt there has
  a complete example. Multiple choice, free text and defend a view have no content.
- What a kind does not need may be left out. Only multiple choice needs `choices`. Order, match, timeline, same time, sort
  and spot need no `answer` and no `source_quote`, as both are made from `content`. Who am I needs an `answer`, but its
  `source_quote` is made from the clues. It needs no `question` either, and neither does spot the mistake: they always ask
  the same.
- Some prompts ask for fields that only make the model think, such as `items_are` or `reasons`. The app does not read them,
  except the `when` of an event, which it checks and does not store.

An AI-chosen card has a form of its own, which is in the prompt in [ai_chosen.py](../quiz/llm/ai_chosen.py).

## Rules the code keeps

What a type holds and can do is in its file in `quiz/question_types/`, and what it can answer to the rest of the app in
[base.py](../quiz/question_types/base.py), with a normal answer for each. These rules go across the files:

- **Which check goes where.** Making the object of a type checks only what holds for every card, such as three to five
  events that all differ. What holds only for a new card, or needs the notes, is in `problem_in_new_card`, and what the
  edit form refuses besides in `problem_after_edit`. A check for new cards in the wrong place would keep a card that the
  user edited from loading. So after an edit a match may name an item, but a clue still can't contain the answer.
- **"All different"** compares texts without case, accents, punctuation and a leading "the" (`simplified_text` in
  [texts.py](../quiz/notes/texts.py)). Only the choices of multiple choice are compared in another way (see
  [Multiple choice and free text](#multiple-choice-and-free-text)).
- **One request makes one special card**, with a form for just that kind. Small local models do much better with short
  requests about one thing than with one form that covers everything.
- **Nothing suitable in a section** is a normal answer, an empty list of cards, and not an error. An answer without a
  list of cards is a failed request, and the topic page says so.
- **Blank texts never go to the model.** For an answer, a guess, a case or a reply of only spaces the page asks to type
  one first, and nothing is saved.
- **The form can't cheat.** It has no field that says it is the retry: it is one when a first try comes with it. Which places
  are locked is worked out from that try, so a form can't claim that something wrong was right.
- **The demo answers every request** (`quiz/llm/mock.py`), so that the whole app can be tried without a model.

## How to add a question type

1. Add its name to `Kind` in `quiz/question_types/kinds.py`, and raise `DATABASE_VERSION` in `quiz/migrations.py`, because an
   older app can't read a new kind of card.
2. Write `quiz/question_types/<name>.py`. Copy the type that looks most like it. Start from `PlacementQuestion` when things
   are put in places, from `TypedQuestion` when the user types the answer, and otherwise from `QuestionType`.
   - It needs a `kind` and a `label`, and with `PlacementQuestion` the abstract methods of `placement.py`. Of all the rest in
     `base.py` it only needs what differs from a normal card.
   - Its fields are what is stored in `Card.content`. Where its checks go is in [Rules the code keeps](#rules-the-code-keeps).
   - It may use `quiz/notes/`, `quiz/models.py`, and of `quiz/llm/` only `base.py`, `schemas.py`, `card_prompts.py`,
     `answer_prompts.py`, `puzzle_checks.py` and `grading.py`. The requests in the other files there use `quiz/cards/`, and
     that uses the types, so importing them would be a circle. Nor may it use `quiz/timeline/`, whose `database.py` uses the
     registry of the types.
3. Add the class to the list in `quiz/question_types/registry.py`. The app and the tests now stop with a message when the
   class has no name, no label, or not all methods of `PlacementQuestion`. They can't name what the next steps add: until
   those are done, some tests fail with a less clear message.
4. Write `templates/questions/<name>.html` and `templates/answers/<name>.html` in `quiz/web/`. Both
   get the `card`. The question also gets what `first_step()` returns, and the answer what the route adds. A name that is
   not there is an error.
5. Where do its cards come from?
   - From a prompt of its own, one card at a time: give the class a `special_prompt`, and it takes turns with the other
     special types. Add a rule for the demo in `quiz/llm/mock_cards.py`, and an example of what the model answers to
     `SPECIAL_CARDS` in `tests/raw_cards.py`. Should the LLM also judge its cards? Then give the class a `puzzle_check` and a
     `puzzle_text`.
   - From the timeline, without a model: give the class `from_timeline`, and make the cards in
     `quiz/generation/timeline_questions.py`.
6. Does it store something? Then add an example to `CONTENT_EXAMPLES` in `tests/factories.py`.
7. How is it answered? A route names the classes it takes in `must_be`, and refuses all others. Where a class has to be
   added and is not, the answer is refused, and no test notices.
   - By putting things in places: nothing to do. `/quiz/place` and `/quiz/check` take every `PlacementQuestion`.
   - By tapping one of four choices, as in "Around the same time": let `choices()` give them, and add the class to `must_be`
     in `/quiz/choose` (`quiz/web/routes/quiz.py`). Its templates can include those of multiple choice.
   - With a text that is graded like free text: add the class to `must_be` in `/quiz/grade`
     (`quiz/web/routes/typed_answers.py`).
   - In a new way: add a route in `quiz/web/routes/`. `/quiz/spot` in `puzzles.py` is an example for a tap, with one retry,
     and `/quiz/guess` in `typed_answers.py` for a text. How such a route starts and ends is in
     [Answering a question](ARCHITECTURE.md#answering-a-question).

   **I don't know** and the rating at the end work for every `TypedQuestion`. When its form has other fields than
   `answer_text`, `/quiz/dont-know` also has to know what to save of them.

   The answer text it saves must be readable on its own: the history shows it as it is. When the question and that
   answer don't say what was asked, such as the clues of "Who am I?", show it in `templates/asked/<name>.html`.
   The lists of cards on the topic page show that file too, between the question and the answer. Their search looks for
   words in the question, the answer, `editable_texts()` and `fixed_texts()`.
8. Update the tests with a fixed list of types: `tests/test_kinds.py`, `tests/test_question_types.py` and, for a type that
   the demo can make from one sentence, `tests/test_llm_mock.py`. `tests/test_migrations.py` has the number of step 1.
9. Describe it above, in "The types", and play it once in the demo.

## Using Ollama

- `OLLAMA_URL` in `.env` says where Ollama runs, for both models. [SETUP-LLM.md](SETUP-LLM.md) explains how to connect
  an LLM.
- Connecting fails within 5 seconds when the computer with Ollama is off or asleep, so the quiz falls back to self-rating
  quickly. Waiting for an answer may still take minutes.
- `scripts/check_llm.py` tells in plain words whether the configured LLM works: is it reachable, is the model there, and
  does it return a usable grade for a small built-in example. With two models it checks both, and asks the card maker
  for a card of the example. It never prints the API key.
