# JGM Company OS

**An AI-first operating system for small companies.** Each company gets its own team of AI agents, hard safety locks on
anything that is sent, spent or deleted, and data walls that keep one company's content out of every other company's
reach. It runs three companies in production today.

Built by [JGM Tech](https://jgmtech.com.br), a bootstrapped software company from Curitiba, Brazil. Built on
Anthropic's Claude (Claude Code, hooks, subagents and skills).

> **This is a showcase, not open source.** The code in this repository is published so people can see how the system
> works. All rights are reserved (see [LICENSE](LICENSE)). The production system lives in private repositories; what you
> see here are small, generic teaching examples written for this page, not the production code, with no customer data
> of any kind.

---

## What it is

Most "AI in the company" setups are one chat window and a lot of trust. This one is built the other way around: the
agents do the work, and the risky actions wait for the owner's explicit word.

| Piece | What it does |
|---|---|
| **Agent teams per company** | Each company has its own agents (sales, marketing, finance, legal, operations, customer success, data and dashboards, research and more). An agent is written into its company's repository, so it only exists where that company's data lives. |
| **Safety locks (hooks)** | Locks run before tool calls. Sending in the owner's name waits for his explicit "send" as his latest message. |
| **Four gates** | The owner decides only four things: text sent to a third party in his name, spending above a cap, deleting third-party data, and anything irreversible. Agents do everything else and log each decision for a weekly review. |
| **Data walls** | Each company keeps its content in its own repository and account, and a session works inside one company's folder. Only the *method* is shared between companies. |
| **Open-items ledger** | Every request the owner makes, and every pending item an agent lists, is written to an append-only ledger outside git. It survives context compaction: after every compaction the full list comes back. An item closes only with checked proof (a commit, a file, a link, or the owner's quoted word). |
| **Mandatory regression tests** | A pull request that says it is a fix and adds or changes no test file is refused by a CI check. This repository runs the teaching version of that check on its own pull requests; that version lets a change made only of plain .md files through. |
| **Single clock** | Schedules, watchers and follow-ups run on one machine clock (cron / launchd / cloud schedules), generated from one place. Agents never keep their own timers, so nothing fires twice and nothing is forgotten when a session ends. |

## Architecture

```mermaid
flowchart TB
  owner(["Owner<br/>decides 4 gates"])

  subgraph session["Agent session (Claude Code)"]
    main["Main agent<br/>one topic per answer"]
    subs["Specialist subagents<br/>reviewers, executor, advisors"]
    main --> subs
  end

  subgraph locks["Safety layer (hooks, run before tool calls)"]
    send["Send gate<br/>needs the owner's 'send'"]
    wall["Data wall<br/>a session touches only its own folder"]
  end

  subgraph memory["Memory that survives compaction"]
    ledger["Open-items ledger<br/>append-only, outside git"]
    log["Owner's messages log<br/>+ decision diary"]
  end

  subgraph companies["One repository per company"]
    a["Holding<br/>own agent team"]
    b["Client 1: business<br/>network<br/>own agent team"]
    c["Client 2: recruitment company<br/>own agent team"]
  end

  clock["Single clock<br/>cron, launchd, cloud schedules"]
  ci["CI<br/>fix needs a regression test"]

  owner -- "requests, 'send', 'yes'" --> main
  main --> locks
  locks -- "allowed" --> companies
  locks -- "denied + reason" --> main
  main <--> memory
  clock --> main
  companies --> ci
```

## In production

The system runs three companies today:

1. **Our holding (JGM Tech):** sales, proposals, finance, site and brand, product.
2. **A business-network client:** a lead engine for its field team, an offline-first field app and a knowledge base
   that keeps the source and date of every fact.
3. **A recruitment company:** its own agent team in its own repository and account, walled off from the other two.

The company agents are written and being validated in daily work; we say "written", not "proven". The production
system lives in private repositories.

Client names, client data and the internal setup of the locks are not part of this showcase.

## What is in this repository

| Path | What it shows |
|---|---|
| [`examples/hooks/send_gate.py`](examples/hooks/send_gate.py) | A pre-tool hook for send tools: the owner's order to send must be his last message. A demonstration of the decision, not ready to use (see below). |
| [`examples/hooks/data_wall.py`](examples/hooks/data_wall.py) | A pre-tool hook for the file tools (Read, Edit, Write, NotebookEdit, Grep, Glob): each call may touch only the folder of the company its working directory is in. |
| [`examples/ci/fix_has_test.py`](examples/ci/fix_has_test.py) | A teaching version of the CI check that asks a fix for a regression test. Standard library only. |
| [`examples/open_items/open_items.py`](examples/open_items/open_items.py) | A simplified open-items ledger: append-only, closes only with proof, handed back after compaction. |
| [`examples/agents/agent-template.md`](examples/agents/agent-template.md) | The template every company agent is written from. |
| [`examples/settings.example.json`](examples/settings.example.json) | How the hooks are wired into Claude Code. |
| [`tests/`](tests/) | Tests for the examples (yes, the showcase follows its own rule). |

Run the tests with `python3 -m unittest discover -s tests` (Python 3.9 or later, standard library only).

## What these examples do

- The send gate allows a send tool only when the latest entry it does not skip is the owner's explicit order to send.
- The data wall allows only paths inside the session's own folder (or a declared shared folder); everything else is denied.
- The send gate and the data wall deny any input outside their closed format, and any error while deciding.
- The CI check refuses a fix that adds or changes no test file, unless it changes only plain .md files, and this repository runs it on its own pull requests.
- The open-items ledger never blocks work: when it fails, it says so in a visible message.
- Each example lists its rules at the top of its file, and every rule is the docstring of a test.

## What these examples do not do

- The data wall does not read shell commands. A command has many ways to reach a file; walling those off needs the
  operating system's own permissions, such as a separate user account for each company.
- The data wall checks the folder a search starts from, not the links inside that folder.
- The data wall denies every folder that is not declared, temporary folders included, and every path written with
  .., a space at either end or another unusual form, even when it would lead somewhere allowed.
- The data wall denies an empty text value, so it also denies writing an empty file or an edit that deletes text.
- The data wall reads the working directory of each call, not the folder the session started in: a session that
  moves into another company's folder (cd) belongs to that company from then on.
- The data wall denies tool options it does not list, such as Grep's -o or Read's allow_large, and glob patterns
  with braces, such as **/*.{ts,tsx}.
- The data wall follows links in the working directory too: a session whose working directory is a link into a
  company's folder belongs to that company. A hard link inside an allowed folder counts as part of that folder.
- The send gate gates only the exact tool names it lists; a send tool with another name, such as sendMessage or
  send-email, is not gated.
- One order to send covers every send until the owner's next message.
- The send gate knows only a few kinds of transcript entries; any other entry after the order makes it deny. In the
  real sessions we measured, the program wrote such an entry after every owner message, so as published this gate
  refuses practically every send, even right after the order. It shows the decision; it is not ready to use.
- The send gate reads the transcript only for a send tool: any other tool passes even when the transcript is missing
  or damaged.
- The send gate trusts the transcript path it is given; it cannot tell whether that file is the session's real
  conversation.
- The fix check lets through a change made only of plain .md files, and does not read a line that is a git revert,
  Revert "...", as a fix.
- The fix check reads words, not intent: a fix described without the word passes, and any test file with new
  content counts, even one that tests nothing or one that only weakens a test.
- The ledger keeps its file in ./.open_items by default, inside the repository, with the owner's words in it: add
  it to .gitignore or set OPEN_ITEMS_DIR outside the repository.
- The ledger checks that a proof exists, not that it proves anything: any existing file or any github.com link
  closes an item.
- None of the examples resists someone who can change its files, its settings or its configuration.

## Design rules we hold ourselves to

- **The gate is the owner's word, never the owner's hand.** After he says yes, the agents execute; he never pastes
  commands.
- **Done means proof.** A live page, a passing test, a commit. Without it, an agent says it did not verify.
- **A lock that cannot decide refuses.** Bookkeeping that fails never blocks work, and says so.
- **Method crosses companies, data never does.**

## License

Copyright (c) 2026 JGM Tech. All rights reserved. This is a showcase: you may read the code here, but no license to
use, copy, modify or distribute it is granted. See [LICENSE](LICENSE). For a commercial conversation, reach us through
[jgmtech.com.br](https://jgmtech.com.br).

---

## Em português

**JGM Company OS** é o sistema operacional de empresa com IA no centro que a JGM Tech construiu e usa: um time de
agentes para cada empresa, travas em tudo que envia, gasta ou apaga, e muros de dado entre as empresas. Hoje roda três
empresas: a nossa holding, uma rede de negócios e uma empresa de recrutamento.

Peças: times de agentes por empresa; travas que rodam antes das ações de risco (o envio no nome do dono espera o
"envia" dele); quatro portões que só o dono decide; muros de dado (só o método cruza de empresa); livro de pendências que
sobrevive à compactação da conversa; teste de regressão obrigatório em todo conserto; e um relógio único para tudo que
é agendado.

Este repositório é uma **vitrine, não código aberto**: todos os direitos reservados. Os exemplos são pequenos e
genéricos, escritos para esta vitrine; não são o código de produção e não têm nenhum dado de cliente. Nomes de
clientes e o desenho interno das travas não fazem parte desta vitrine. Contato pelo site
[jgmtech.com.br](https://jgmtech.com.br).
