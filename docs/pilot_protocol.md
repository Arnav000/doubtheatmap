# Pilot protocol (draft for Arnav to finalise)

A small randomised study of whether teacher-approved AI explanations help students. It runs in 2–3 real lectures, with the faculty member's agreement and the students' informed consent. **Check first whether the university needs ethics/IRB approval, or a formal exemption,** for a randomised study whose results will be published. Nothing in this document replaces that check.

## What the study asks

When students mark part of a slide as confusing and the teacher approves an AI-drafted explanation for it, do students who see the explanation answer the teacher's own question on that idea more accurately than students who don't?

## How it works

1. The teacher turns on **Run this lecture as a study** before the lecture. It can't be turned off once students have opened an explanation.
2. During or after the lecture, students mark confusing regions as usual. The teacher asks for explanations, reviews them, and approves the good ones.
3. For each approved explanation in a study lecture the teacher writes one **check question** (the transfer question): four options, on the same idea, worded differently from the AI's questions. Only then do students see a "?" marker on that region.
4. When a student taps the marker, the server puts them in one of two groups for that region, at random but reproducibly:
   - **Explanation:** the explanation, then the check question, then the AI's two questions, a "did this help?" vote and an "I'm still confused" button.
   - **Questions only:** the same three questions and the "still confused" button, without the explanation.
   Each student is in the explanation group for some regions and the questions-only group for others.
5. Every student answers the check question first. Each question can be answered once, and the right answer and its reason are shown after answering.

**Option to decide before the pilot:** show the explanation to questions-only students after all three of their answers are locked. That leaves both measures untouched, and nobody misses out. If chosen, votes and "still confused" after the reveal are not logged. (Not built yet: say if you want it.)

## Consent text (shown to students before the lecture, and on the student page)

> This lecture is part of a small study of AI-written explanations, run by [your name] with [faculty name]'s agreement. For each highlighted part of a slide you may see an explanation, or only a short quiz. Every explanation was checked by your teacher before you see it. Your answers are anonymous: we never ask for your name or email, and nothing you do here affects your marks. Taking part is voluntary. You can stop at any time by closing the page, and you can ask for your answers to be deleted (see below). If you have questions, contact [contact].

The student page shows a short version of this notice whenever the lecture is run as a study.

## What is collected

All of it is tied only to a random participant id that the server issues when a student joins. The id is stored in a cookie on the student's device. No names, emails, student numbers or IP addresses are stored with it.

| Data | Why |
|---|---|
| Which explanations a student opened, and their group for each | To compare the groups fairly, and to check that both groups opened at the same rate |
| Each answer: the option chosen, whether it was right, the group | The main measure (check question) and a secondary one (AI questions) |
| "Did this help?" votes (explanation group only) | A secondary, descriptive measure |
| "I'm still confused" | A secondary, descriptive measure |
| Confusion marks on slides | Already collected by the app; used to find the regions |

Rate-limit counters hold the participant id for a few minutes and are deleted within a day.

## Duration

The study runs during 2–3 lectures, plus the following week for students who review the slides afterwards. The data is analysed within a month of the last lecture.

## Anonymisation and deletion

- **Anonymous by design:** the participant id is random and is not linked to any identity. The teacher sees counts and rates, never an individual student's answers.
- **Deleting a lecture deletes everything collected for it** (participants, marks, views, answers, votes), by cascade in the database.
- **Deleting one student's data:** a student can ask, through the teacher, for their answers to be deleted. Because the app does not know who they are, they need the participant id, which can be shown on their device on request. (Not built yet: until it is, deletion is by lecture only. Say if this is needed before the pilot.)
- **After the analysis:** the report holds only aggregate numbers. The raw rows are deleted by deleting the lecture within 3 months of the last lecture, unless the faculty member asks for a shorter period.

## Analysis (fixed before the data is seen)

`python -m eval.pilot --lectures <id> [<id> ...]` pools every lecture of the study and writes `report.md` and `report.json` (D-048):
- **Primary:** check-question accuracy, explanation group minus questions-only group, with a 95% cluster-bootstrap interval over students.
- **Secondary:** the same for the AI's questions; the "helpful" rate; the "still confused" rate per group; open and answer counts per group; a per-region table.
- Every recorded group is checked against the assignment rule. Explanations withdrawn by the teacher during the study stay in the analysis and are flagged.
- The result is reported with its interval whatever it shows, including no effect. With 2–3 lectures the study is probably too small to detect a modest effect, and the write-up will say so.
