# Climate Mesh user test: facilitator script

About 20 minutes with one person who is not on the team, ideally the school's site
manager. The **facilitator** reads this script and stays neutral; the **note-taker**
times and fills in the observation form. Roles only on paper, never names.

## Before they arrive

1. Start the demo and both screens, each in its own terminal:
   `python run.py --mode demo --scenario flood --judge-mode`,
   `python -m streamlit run dashboard/app.py` and
   `python -m streamlit run dashboard/street.py --server.port 8502`.
2. Dashboard: `http://localhost:8501`, Live Map tab, scrolled to the top, sidebar
   closed. Street display for the probes, on the largest screen you have:
   `http://localhost:8502/?node=REGENTS-CANAL`.
3. Check that **Read the situation aloud** speaks (it needs an offline voice) and the
   sound is on. Phones face down; nothing recording. Stopwatch ready.

## Consent and purpose (read exactly)

"We are testing our flood-warning screens with made-up demonstration data, not
testing you: there are no wrong answers, and you can stop at any time. We will only
write notes about what you do and say, with no names and no recordings or photos;
is that all right?"

Go on only after a clear yes. Then: "As you go, please say what you are looking at
and thinking."

## The task (read exactly, then stay silent)

**"There is a flood warning somewhere in this system. Find it and tell me what you
would do."**

- Start the stopwatch at the end of the sentence. The note-taker writes down when
  they first move towards the warning, name the place, and say an action.
- Stay silent: no pointing, nodding or hints. If asked: "What would you do if we
  weren't here?" If stuck for a minute: "What are you looking for?"
- Stop at 5 minutes, or once they have said what they would do.

## Three follow-up questions

1. Point at the warning's score (for example 100/100): "What did you think this
   number meant?"
2. "Would you have acted on it? Why, or why not?"
3. "What is missing before you would trust it?"

## Accessibility probes (about 8 minutes)

1. **Distance.** They stand where they would normally see a wall screen (measure
   it, for example 3 m). "Read me the place, the level and the first thing to do."
2. **Larger text.** Add `&large=1` to the street address (dashboard: sidebar,
   Larger text). "Is this easier? Would you need it bigger?"
3. **Colour-blind palette.** Add `&palette=cb` (dashboard: sidebar, Colour-blind
   safe colours). "Can you still tell how serious it is? Which is clearer?" Never
   ask about their own eyesight.
4. **Read aloud.** On the dashboard press Read the situation aloud. "From that alone,
   where is the problem and what would you do?"

## Close

"Thank you. Everything you saw was demonstration data: there is no real flood
warning." Ask if there is anything else; promise nothing. Type up the form the same
day (see `after_the_test.md`).
