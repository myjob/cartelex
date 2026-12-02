 `2026-11-27


recap: You're checking whether the cartel and legal assessment periods start too close together; the three biggest matching cases turned out to be real overlaps, though the extracted legal start dates were late. 

The run gave 32 True, 361 False and 394 NA, with the NA count raised by decisions that now lack a cartel_period row. I'm pulling titles, verdicts and start-date events for the three True cases with the most chunks: 38233_87_1, DEC-AT39839-20130123 and CELEX-32001D0791. · summary

  Ran 1 shell command

Next I'll check each decision's own text for the true infringement window and the first procedural step.

  Ran 1 shell command

I'll pull two more passages: the Telefónica/PT procedure before the January 2011 opening, and the date its clause ended.

  Ran 1 shell command

None of the three is a case of the same event being used for both start dates. All three are real overlaps that follow from the type of case: a notified agreement, an ongoing abuse of dominance, and a clause that was public. Even so, the extraction got the legal start date wrong in all three, and the cartel period wrong in two of them.

Wanadoo Interactive (38233_87_1, 308 chunks): abuse of dominance under Article 82, predatory pricing

┌──────────────┬─────────────────────────────┬─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│              │          Extracted          │                                                   What the decision says                                                    │
├──────────────┼─────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Infringement │ 2000-10 : 2001-01           │ "The period covered by this Decision runs from January 2001 to October 2002" (recital 4)                                    │
├──────────────┼─────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Legal start  │ 2001-09-18 (firms informed) │ sector inquiry opened 27 July 1999, which the decision cites in its opening references; proceedings opened 19 December 2001 │
└──────────────┴─────────────────────────────┴─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘

- The extracted period is wrong: it ends 21 months too early and starts 3 months too early.
- The legal start is not the earliest step. The 1999 sector inquiry is the first row of heideltime_event_agg, but the LLM skipped it.
- Why it matches: an abuse of dominance is investigated while it is still going on, unlike a secret cartel found years later. With the correct dates the result depends on which first step counts. Using the case-specific step (2001-09-18), it is still a match with an 8-month gap. Using the 1999 sector inquiry, it is not.

Telefónica / Portugal Telecom (DEC-AT39839-20130123, 271 chunks): non-compete clause, Article 101

┌──────────────┬───────────────────────────────┬────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│              │           Extracted           │                                                   What the decision says                                                   │
├──────────────┼───────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Infringement │ 2010-09-27 : 2011-02-04       │ correct: the clause took effect at the closing on 27 September 2010 and was ended on 4 February 2011                       │
├──────────────┼───────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Legal start  │ 2011-01-19 (proceedings       │ the Spanish authority (CNC) found the clause in September 2010 and sent the Commission its documents on 7 October 2010     │
│              │ opened)                       │ (recitals 3–4)                                                                                                             │
└──────────────┴───────────────────────────────┴────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘

- This is a real match. The clause was in a public share-purchase agreement and was spotted within days. The Commission opened proceedings while it was still in force.
- The legal start is still late. The earliest Commission step is October 2010, which would make the two starts even closer.

Glaxo Wellcome, notification (CELEX-32001D0791, 167 chunks): vertical restraint, Article 81

┌──────────────┬───────────────────────────────┬────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│              │           Extracted           │                                                   What the decision says                                                   │
├──────────────┼───────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Infringement │ 1998-03-09 : 1998-06-29       │ the start is correct (new sales conditions applied from 9 March 1998). The end is wrong: 29 June 1998 is only the date of  │
│              │                               │ a new price list, and the conditions stayed in force until the decision                                                    │
├──────────────┼───────────────────────────────┼────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ Legal start  │ 1998-07-28 (supplementary     │ 6 March 1998: GW SA notified the conditions to get a negative clearance (recital 2)                                        │
│              │ notification)                 │                                                                                                                            │
└──────────────┴───────────────────────────────┴────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘

- This match is built into the case type. The company notified the agreement to the Commission three days before applying it, so the conduct and the procedure start together.
- The legal start picks the supplementary notification instead of the original one.

★ Insight ─────────────────────────────────────
- The 12-month test assumes a secret cartel that the Commission discovers years later. A notified agreement, an ongoing abuse of dominance, or a publicly announced clause can legitimately start within months of the procedure. So "True" really means "check the case type", not "extraction error". Combining it with law_article_operative (Article 82/102) or a notification flag would separate the genuine matches from mix-ups.
- The legal start was late in all three cases, even though the instruction says "whichever is earliest". The model picked a later formal step (informing the firms, opening proceedings, the supplementary notification) over an earlier informal one (sector inquiry, a national authority passing on documents, the original notification). The earlier step was in heideltime_event_agg for Wanadoo. I didn't check whether it was there for the other two.
  ─────────────────────────────────────────────────

The 32 True cases may still include real mix-ups. The same-day starts I flagged earlier (39759_3071_5, 40009_2461_5) fit that pattern better, but these three are not examples of it.

I didn't add anything to ISSUES.md. Two issues are worth logging there if you agree: the legal start not being the earliest step (3 of 3 cases), and wrong cartel period ends (Wanadoo, Glaxo).

Cooked for 1m 1s · done 7:48 PM

recap: You're checking whether the cartel and legal assessment periods start too close together; the three biggest matching cases turned out to be real overlaps, though the extracted legal start dates were late. Next, dec