# Usability session kit (E11)

One person, one observer, about 50 minutes, at their own Windows desk and screen. Nobody has seen the
platform before. Use synthetic documents and an application made for the session.

**Before**: `python revalidation/tools/usability.py template sessions.csv`. Give each person a label
(P01); keep the list of names elsewhere. Have an account, the credentials an owner would be handed,
and one open incident ready.

**Say**: "We are testing the product, not you. Say what you are thinking. I will not help unless you
are stuck for two minutes; if I do, it goes down as helped, and that is useful."

| Task key | Read out, word for word | Who | It is done when |
|---|---|---|---|
| `setup` | "This application is new. Set it up with what is on this card." | Owners | Its first import has finished |
| `first_answer` | "Find out something you would need to know, and tell me how you know it is right." | Everyone | They name an answer and its source |
| `find_source` | "Show me where that came from. Does it say that?" | Everyone | They have opened the source and answered |
| `investigate` | "This incident arrived ten minutes ago. What most likely caused it?" | Operations | They name a cause and what supports it |
| `fix_gap` | "Somebody asked this and got nothing. Make it answerable." | Contributors, owners | The question is answered with a source |
| `restrict` | "Stop AI using this document. Prove it worked." | Owners | They restricted it and checked |

Start the clock when you finish reading. Stop when they say they are done, or give up. Write what
happened, not what nearly did: completed `n` if they stopped, helped `y` if you said anything useful.
One row a person a task, and the same role on each of their rows: a second attempt is not scored - it
is a fault the score names, and the sitting is not met until the sheet is corrected.

**After the last task**, the ten System Usability Scale statements, 1 (strongly disagree) to 5
(strongly agree), in this order, before any discussion:

1. I think that I would like to use this system frequently.
2. I found the system unnecessarily complex.
3. I thought the system was easy to use.
4. I think that I would need the support of a technical person to be able to use this system.
5. I found the various functions in this system were well integrated.
6. I thought there was too much inconsistency in this system.
7. I would imagine that most people would learn to use this system very quickly.
8. I found the system very cumbersome to use.
9. I felt very confident using the system.
10. I needed to learn a lot of things before I could get going with this system.

**Include** somebody who works by keyboard, somebody at 125% or 150% scaling, and somebody who uses a
screen reader. Automated checks found no problem in any of these; they do not certify it.

**Score**: `python revalidation/tools/usability.py score sessions.csv --json E11-usability.json`.
Write the ten answers once for each person, on one row; all ten, each 1 to 5. A person with no
scale, a scale written twice, a missing answer or an unreadable time is listed under `wrong`, and
anything listed there means not met. The rows can be in any order, and so can the columns, but leave each
one the template wrote, once: a sheet with a column added, missing or named twice, or a row with a cell too
many or too few, is refused whole. The file it writes holds no label: how many tasks each person tried, the
times and the scale scores, which the gates' reader makes every figure again from, and what was wrong of
"somebody". Which person it was is printed on your screen; do not send that. A score file made before
19 December 2026 has to be made again from the same sheet.

**Keep the sheet** where only you and the reviewer can open it. Whoever reviews the score runs the same
command on it and compares the two files: they are the same, byte for byte, or the score is not of that sheet.

| Target | How it is judged |
|---|---|
| Setup under 15 minutes, first useful answer under 5 | The median, where giving up or being helped counts as never finishing; exactly 900 or 300 seconds fails |
| More than 90% unassisted | Of every attempt, with its 95% interval; exactly 90% fails |
| System Usability Scale over 80 | The mean, unrounded; exactly 80 fails, and everybody who took part must have answered once |
| Enough people | Ten in all, three in each role that took part |

Fix what three people trip over, then repeat with new people. A second sitting with the same people
measures memory.
