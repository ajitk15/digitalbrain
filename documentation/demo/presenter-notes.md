# Presenter notes

## 1. From documents to knowledge graph

The process begins with **uploading the project documents**, such as business requirements, design documents and other project artifacts, and **connecting sources** like **Jira** for tickets and **GitHub** for code.

Each document is **converted to Markdown** using Microsoft's **MarkItDown** library. **Before anything is built from it, the platform checks its quality**: is the text readable, does it have proper headings and sections, and is anything left as TBD or TODO? Each document gets a **score out of 100**.

It also **scans for personal data**, such as a patient name or medical record number, and **tags it as PII or PHI**.

**Only then** is the content turned into a **knowledge graph**.

The knowledge graph is built on **GraphRAG** rather than only traditional chunk-based RAG, using **entities and relationships** for **higher accuracy**.

During retrieval, it identifies the relevant nodes in the graph **semantically** and **traverses up to two hops**.

So it follows **only the relevant connected information**, providing the **full context without overloading the context window**.

There are **two approaches** to building the knowledge graph.

- One extracts the structure **by rules, at no cost**.
- The other adds an **LLM for AI enrichment**, where the model identifies **additional relationships** based on content.

## 2. Graph quality

Once the graph is built, **the platform checks its quality**.

**First**, one **overall status** backed by **five checks**:

- **Every document** is in the graph.
- **Every link quotes its source.**
- Documents are **connected**, not orphan.
- **AI links are kept only if verified.**
- Questions **find the right document**.

**Second**, it **tells you what to fix**.

**Third**, **every version is measured**, each version is compared with the last version.

---

## 3. Use case: QA defect (Code Factory)

Let me walk you through one the use case related to **QA Defect**

**[On Screen]**

- **"Patient consent field is not verified before data extracted and shared with the partner"** That's the defect captured in this **Jira ticket**.
- To fix it, we need to understand the **business requirement**, the **gap found during the testing**, and the **code involved**, this where our **Digital Brain helps**
- Now let's look at how this QA Defect fix executes .

**[On Screen]**

I **pre-run** this defect due to the time constraints.

**[On Screen]**

- It starts with **Pre-checks** and ensure **all required information is available** before starting the defect fix.

**[On Screen]**

And then it moves to **analysis phase**

- Where It starts by **triaging the ticket** and gathering **relevant evidence** from the **Knowledge Graph** and the **Code Graph**.
- The graph traversal begins with **what is mentioned in the ticket** and **follows related connections** to uncover **additional requirements and context** that may **not be explicitly specified in ticket** but exists in project documentation.
- Based on this evidence, the system **identifies potential gaps** and **automatically drafts recommendations for review**.

**[On Screen]**

- Although the request may be to fix a **single defect**, the gap analysis can **uncover additional related gaps**. This is where the **Knowledge Graph adds value** by identifying **correlated gaps** and classifying them as **Ticket-Stated, Functional, or Non-Functional**, along with their **criticality**.

**[On Screen]**

Let's look at **one gap in detail**. It clearly explains **the issue, the proposed fix, the supporting evidence, and the impacted files**, with **complete traceability back to the source**.

**[On Screen]**

- **Once the gaps are approved**, the **implementation agents take over**, generate the code, perform the tests, and review the results.

**[On Screen]**

- Once the defect is fixed, we need make sure the **knowledge and code graphs gets regenerated**, up one **user approval**,
- also it clearly show the **new linkages for subsequent defect resolution**

This how One Digital Brain that **supports the whole lifecycle**: from a **Jira ticket**, to the **requirement**, to the **code fix**, to **production support**. And **every step is traceable to its source**.

That's all for demo, let me jump back to slide and share few more details on **challenges, key learnings and timeline**

---

## 4. Use case: Production support (ServiceOps)

Let me walk you through one use case related to **Production Support**

**[On Screen]**

- This is an **incident from ServiceNow**: the CarePath API is returning errors **after a recent release**.
- To resolve it, the engineer needs to know **what changed**, **whether it has happened before**, and **how it was fixed last time**. This is where **Digital Brain helps**.
- **Incidents, changes, knowledge articles and automations** are already imported from ServiceNow and **linked together**.

**[On Screen]**

- When we open the incident, the platform shows **what's around it**: **similar past incidents**, **recent changes on the same system**, and the **runbook passages** that apply.
- These links are **built by rules** from the records themselves, and **each one shows why it was made**.

**[On Screen]**

And then we **ask AI to triage it**.

- It reads the incident, the similar incidents, the recent changes and the runbooks, and **can look further when it needs to**.
- **Personal data is masked** before anything is sent to the model.
- It comes back with **ranked possible causes**, each **quoting the record or runbook** it is based on.

**[On Screen]**

- If a recent change removed what fixed a similar incident before, it is **flagged first**: **"a change may undo the last fix."**
- That's often the **fastest route to the real cause**.

**[On Screen]**

- It also **suggests automations**, but **only for a reason**, such as one that resolved a similar incident or one the runbook names.
- **Nothing is executed automatically.** **"Simulate run"** shows exactly what would be sent, and **sends nothing**.

**[On Screen]**

- Once the engineer **confirms the actual cause**, that confirmation is **recorded and linked to the incident**.
- **The next similar incident sees it straight away**, and the lesson is **offered back into the knowledge base for approval**.

**[On Screen]**

- On the **Knowledge Map**, the incident sits **next to the requirements, design and code** it touches, so **operations and engineering share one view**.

This is how Digital Brain **closes the loop**: from a **production incident**, to its **cause**, to the **fix**, and **back into knowledge**. And **every step is traceable to its source**.
