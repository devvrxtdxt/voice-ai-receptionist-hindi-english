# Knowledge search: measured

32 tuning questions and 16 held-out questions (never used to choose settings), many worded differently from the documents, plus 10 off-topic questions; 53 chunks.

| Search | tuning: hit@1 | tuning: hit@3 | held-out: hit@1 | held-out: hit@3 | MRR (all) |
|---|---|---|---|---|---|
| keywords only | 69% | 91% | 69% | 88% | 0.80 |
| meaning only | 97% | 100% | 88% | 94% | 0.96 |
| hybrid, equal weights | 88% | 100% | 81% | 88% | 0.91 |
| hybrid, keywords x0.3 | 100% | 100% | 81% | 81% | 0.95 |

## The relevance gate

- Lowest best-similarity of an on-topic question: **0.63**
- Highest best-similarity of an off-topic question: **0.63**
- Gate in use: **0.60**: 48/48 on-topic answered, 9/10 off-topic refused

## Not first with the setting in use

- How do you send test reports?
- Is there a chemist near the clinic?
- Who can advise me on vaccines before travelling abroad?
