---
candidate_name: "Amgoth Vijay Kumar"
github_repo: "https://github.com/Amgothvijaykumar/ERP_AI_Support_Ticket_Assistant"
llm_models: [Groq, model openai/gpt-oss-20b,]                # provider, model and purpose, e.g. ["OpenAI gpt-x (solutions)"]. Use ["none"] if no LLM is used.
embedding_model: "None"           # e.g. "bge-small-en". Use "none" if none is used.
retrieval: "Local BM25-style lexical ranking with an exact error-code boost; up to 5 candidates retrieved."                 # one line, e.g. "BM25 + vector search, top 5"
storage: [JSON knowledge index at index/knowledge.json]                   # e.g. ["LanceDB"] or ["JSON files"]
extensions_built: []          # optional extras built, from: mcp, graphrag, smarter_retrieval, better_testing, safety, cost_speed
avg_cost_usd_per_ticket: 0.0002 dollars # must equal the value in metrics.json
p95_latency_seconds: 0.0      # 95% of tickets complete within this many seconds
---

<!-- WRITE THIS REPORT YOURSELF. Do not use ChatGPT, Claude or any other AI tool to write, rewrite or edit it.
     A spell-checker is fine. Short bullet points and plain English are fine.
     We are assessing your own reasoning, not polished text.

     Rules:
     - Keep the 7 "## N." headings exactly as written, in this order. Do not add ### headings.
     - Stay within each section's word limit (shown in brackets). Code blocks and tables are not counted.
     - About 1,000 words in total is sufficient.
     - Be specific: name real ticket IDs, real numbers and real files from your repository.
     - Delete all comments such as this one before you submit. -->

# Report

## 1. Summary
<!-- [max 80 words] What did you build, and what is the strongest aspect of your solution? -->
- **Python CLI:** Implemented four commands: `index`, `predict`, `evaluate`, and `view`.
- **LLM Integration:** Integrated Groq using the `openai/gpt-oss-20b` model.
- **Best Evaluation Result:** Achieved a citation hit rate of **1.0000 (100%)** on the practice set.

## 2. Architecture
<!-- [max 150 words + one diagram]
     The steps and flow of the assistant are your own design. Show them in ONE Mermaid diagram.
     Then, in numbered steps, follow ONE ticket from practice_tickets.json (name its ID) through your system.
     State in one line why you chose this flow over a simpler one. -->
```mermaid
flowchart TD
    A["python -m solution"] --> B["CLI (cli.py)"]

    B -->|index| C["retrieval.py"]
    C --> D[("knowledge.json")]

    B -->|predict| E["Read Ticket JSONL"]
    E --> F["Load Knowledge Index"]
    D --> F

    F --> G["Lexical Retrieval"]
    G --> H["Groq Analysis"]
    H --> I["Local Decision Logic"]

    I --> J["Safe Solution"]
    I --> K["Technical Fix"]

    J --> L["Prediction JSONL"]
    K --> L

    B -->|view| M["Viewer Filtering"]
    L --> M
    M --> N["Filtered Output"]

    B -->|evaluate| O["Metrics JSON"]

    classDef input fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef process fill:#fef3c7,stroke:#d97706,color:#78350f
    classDef output fill:#dcfce7,stroke:#16a34a,color:#14532d

    class A,E,D input
    class B,C,F,G,H,I,M process
    class J,K,L,N,O output
    
```

## 3. How it decides
<!-- [max 250 words] Bullet points are fine. In a few lines each:
     - R1: can AI handle the ticket? How does your system decide?
     - R2: is the ticket clear? How does your system decide?
     - R4: does it need a developer? How does your system decide?
     - R5: who sees what? How does your CODE prevent anyone except the assigned developer from seeing the fix,
       even if the ticket text asks for it? -->
- **R1:** Explain out-of-scope detection and Groq classification.
- **R2:** Explain Groq judgment and deterministic checks for missing or generic details.
- **R4:** Explain technical keyword detection, developer-resolved ticket evidence, and model classification.
- **R5:** Explain the developer-role and assigned-user checks in `view`.

## 4. Finding the right sources
<!-- [max 150 words] How do you find the right past tickets and module notes for a new ticket?
     Why this approach and not a simpler one? -->
- **Retrieval method:** Describe your BM25-style lexical search and error-code boost.
- **Candidate selection:** Explain the five-candidate retrieval limit and source ID citations.
- **Design choice:** Explain why you chose lexical retrieval instead of embeddings or a vector database.

## 5. Techniques and why
<!-- At most 5 rows. One row per important technique or optional extra. Short phrases are fine.
     "Evidence" = a number from testing, or a real ticket ID where the technique made a difference. -->
| Technique | Simpler option | Why I chose it | Evidence |
|---|---|---|---|
| Lexical ranking and error-code boost | Basic keyword matching | [Explain your design choice] | T-20002, T-10038; citation hit rate: 1.0000 |
| Groq classification | Rule-based classification | [Explain your design choice] | Solvability accuracy: 0.9500; clarity F1: 0.5263; routing F1: 0.8889 |
| Separate technical field and viewer filter | Single solution field | [Explain your design choice] | `test_technical_fix_is_only_returned_to_assigned_developer`; T-20003, T-10043 |
| Repeatable local JSON index | Manual source lookup | [Explain your design choice] | 65 sources; identical SHA-256 hashes across two indexing runs |
| Schema-checked evaluation | Manual evaluation | [Explain your design choice] | 20 practice tickets; `metrics.json` passed schema validation |
## 6. Results
<!-- [max 200 words, not counting the table]
     First, the table. The numbers must be EXACTLY the same as in metrics.json. -->
| Metric | Value on practice_tickets |
|---|---|
| solvability_accuracy |0.9500 |
| clarity_f1 |0.5263 |
| technical_routing_f1 |0.8889 |
| citation_hit_rate |1.000 |
| avg_cost_usd_per_ticket |0.0002 |

<!-- Then: 3 tickets your system got wrong (or nearly wrong). For each one: ticket ID, what happened,
     why, and how you would fix it. If you wrote extra tickets for testing, mention this in one line. -->

## 7. Limitations and next steps
<!-- [max 150 words] Where does your system fail? What would you do with one more week?
     List any assumptions you made where the instructions were unclear. -->
- **Clarity detection:** Discuss the low clarity F1 score and possible improvements to ambiguity detection.
- **Latency measurement:** Report p95 latency only after measuring it in your environment.
- **Retrieval limitations:** Discuss the limitations of lexical retrieval compared with semantic retrieval.
- **Model dependency:** Explain possible Groq API availability and rate-limit issues.
- **Privacy and security:** Discuss the CLI authentication limitation and restricted access to technical fixes.
- **Future improvements:** Identify improvements you would implement with one additional week.
