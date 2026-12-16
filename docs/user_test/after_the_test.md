# After the test: one change, written up honestly

How to turn one user test into one well-made change and an honest write-up.

## 1. Type it up the same day

- Copy the form into the team's notes as written. Keep their exact words, but leave
  out anything that identifies a person: names, colleagues, the room. The
  participant is their role ("the site manager") and nothing more.
- Keep what happened ("scrolled past the Act now panel twice, 0:40") apart from why
  you think it happened ("the panel looks like a heading").

## 2. List every problem with its evidence

For each: what they did or said, the stopwatch time, and how bad it was.

- **Blocked**: they could not find the warning, or would have done the wrong thing.
- **Slowed**: they got there, but late or after a wrong turn.
- **Minor**: a comment or a pause that changed nothing.

Anything that could lead to a wrong action, such as treating a sensor check as a
flood, counts as blocked however quickly it happened.

## 3. Choose one change

- The most severe problem you can fix well in the time you have. If two are equal,
  the one that could cause a wrong action wins.
- The smallest change that removes the cause you saw: wording, order, size or
  position before new features.
- Write a prediction before building it, for example "With the first action in
  larger type on the street display, a person 3 m away will read it correctly."
- One change only: change five things and you cannot tell which one helped.

## 4. Make it properly

A branch and a pull request, before-and-after screenshots of the demo (no people in
them), and a test for any code change, as for every other change in this repository.

## 5. Check it

If you can, give the same task to one more person who has not seen the system, and
compare the result with your prediction. Report it whichever way it goes. If you
cannot, write "not yet re-tested".

## 6. Write it up honestly

- **Who and how**: one participant, their role, the month, demonstration data (flood
  scenario), the device and screen, about 20 minutes, a facilitator and a note-taker.
- **What happened**: the times and the key quotes, including what went badly.
- **What we changed and why**: the problem, its evidence, the change, the prediction.
- **What we do not know**: one person is not a sample; they knew they were watched;
  it was a demonstration, not an emergency; a site manager is one kind of user.

Example, made up to show the shape: "In January we gave the flood task to the
school's site manager (one person, demonstration data). They opened the map first,
named the flooded place after 0:48, and said they would ring the council rather than
take the first step on screen. We moved the Act now panel above the map and put the
first action in bold. We have not yet re-tested with a second person."

Avoid: "users found it easy" (one person is not "users"); averages of one result;
leaving out the bad parts; any description of the participant beyond their role. No
audio, video or photos of the participant are ever taken or kept.
