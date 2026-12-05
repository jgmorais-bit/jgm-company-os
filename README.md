# JGM Company OS

**An AI-first operating system for small companies.** Each company gets its own team of AI agents, hard safety locks on
anything that is sent, spent or deleted, and data walls that keep one company's content out of every other company's
reach. It runs three companies in production today.

Built by [JGM Tech](https://jgmtech.com.br), a bootstrapped software company from Curitiba, Brazil. Built on
Anthropic's Claude (Claude Code, hooks, subagents and skills).

> **This is a showcase, not open source.** The code in this repository is published so people can see how the system
> works. All rights are reserved (see [LICENSE](LICENSE)). The production system lives in private repositories; what you
> see here are small, generic examples rewritten from it, with no customer data of any kind.

---

## What it is

Most "AI in the company" setups are one chat window and a lot of trust. This one is built the other way around: the
agents do the work, and the system makes the dangerous things impossible without the owner's explicit word.

| Piece | What it does |
|---|---|
| **Agent teams per company** | Each company has its own agents (sales, marketing, finance, legal, operations, customer success, data and dashboards, research and more). An agent is written into its company's repository, so it only exists where that company's data lives. |
| **Safety locks (hooks)** | Eight locks run before every tool call. Nothing leaves in the owner's name (email, chat, calendar invite, file share, outbound HTTP write) without his explicit "send" as his latest message. Plus 95 hard-denied commands. |
| **Four gates** | The owner decides only four things: text sent to a third party in his name, spending above a cap, deleting third-party data, and anything irreversible. Agents do everything else and log each decision for a weekly review. |
| **Data walls** | Content from one company never reaches another company's repository, accounts, connectors or published pages. Only the *method* is shared between companies. |
| **Open-items ledger** | Every request the owner makes, and every pending item an agent lists, is written to an append-only ledger outside git. It survives context compaction: after every compaction the full list comes back. An item closes only with checked proof (a commit, a file, a link, or the owner's quoted word). |
| **Mandatory regression tests** | A fix cannot merge unless the same change adds or updates a test. Enforced in CI in every repository, not by memory. |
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

  subgraph locks["Safety layer (hooks, run before every tool call)"]
    send["Send gate<br/>needs the owner's 'send'"]
    wall["Data wall<br/>company A never touches company B"]
    deny["95 denied commands<br/>secrets, force pushes, mass deletes"]
    publish["Publish lock<br/>pages born in the owning account"]
  end

  subgraph memory["Memory that survives compaction"]
    ledger["Open-items ledger<br/>append-only, outside git"]
    log["Owner's messages log<br/>+ decision diary"]
  end

  subgraph companies["One repository per company"]
    a["Holding<br/>16 agents"]
    b["Client 1: federation of<br/>commercial associations<br/>23 agents"]
    c["Client 2: recruitment company<br/>13 agents"]
  end

  clock["Single clock<br/>cron, launchd, cloud schedules"]
  ci["CI on every repo<br/>fix needs a regression test"]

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
2. **A federation of commercial associations:** a lead engine that buys and cross-checks company lists, scores them A to
   D and delivers them to the field team every 15 minutes; an offline-first field app; a knowledge base that keeps the
   source and date of every fact; and a bot that reads recorded meetings.
3. **A recruitment company:** its own agent team in its own repository and account, walled off from the other two.

Some numbers, as of December 2026:

- 52 company agents written (16, 23 and 13) plus 10 shared method agents. The company agents are being validated in
  daily work; we say "written", not "proven".
- 8 safety locks and 95 hard-denied commands in the current setup.
- More than 17,000 commits since June 2026 across 23 repositories, almost all of them private.

What runs in production for clients, and what we sell as a service, is listed at
[jgmtech.com.br/trabalhos](https://jgmtech.com.br/trabalhos).

## What is in this repository

| Path | What it shows |
|---|---|
| [`examples/hooks/send_gate.py`](examples/hooks/send_gate.py) | A pre-tool hook that blocks any "send" tool unless the owner's last message is an explicit order to send. |
| [`examples/hooks/data_wall.py`](examples/hooks/data_wall.py) | A pre-tool hook that stops a session of one company from reading or writing another company's folder. |
| [`examples/ci/fix_has_test.py`](examples/ci/fix_has_test.py) | The CI check that refuses a fix without a regression test. Standard library only; copy one file into any repo. |
| [`examples/open_items/open_items.py`](examples/open_items/open_items.py) | A simplified open-items ledger: append-only, closes only with proof, re-injected after compaction. |
| [`examples/agents/agent-template.md`](examples/agents/agent-template.md) | The template every company agent is written from. |
| [`examples/settings.example.json`](examples/settings.example.json) | How the hooks are wired into Claude Code. |
| [`tests/`](tests/) | Tests for the examples (yes, the showcase follows its own rule). |

Run the tests with `python3 -m unittest discover -s tests`.

## Design rules we hold ourselves to

- **The gate is the owner's word, never the owner's hand.** After he says yes, the agents execute; he never pastes
  commands.
- **Done means proof.** A live page, a passing test, a commit. Without it, an agent says it did not verify.
- **Fail closed on danger, fail open on bookkeeping.** A lock that cannot decide blocks. A logger that fails never
  blocks work, but it never fails silently either.
- **Method crosses companies, data never does.**

## License

Copyright (c) 2026 JGM Tech. All rights reserved. This is a showcase: you may read the code here, but no license to
use, copy, modify or distribute it is granted. See [LICENSE](LICENSE). For a commercial conversation, reach us through
[jgmtech.com.br](https://jgmtech.com.br).

---

## Em português

**JGM Company OS** é o sistema operacional de empresa com IA no centro que a JGM Tech construiu e usa: um time de
agentes para cada empresa, travas em tudo que envia, gasta ou apaga, e muros de dado entre as empresas. Hoje roda três
empresas: a nossa holding, uma federação de associações comerciais e uma empresa de recrutamento.

Peças: times de agentes por empresa; oito travas que rodam antes de cada ação (nada sai no nome do dono sem o "envia"
dele); quatro portões que só o dono decide; muros de dado (só o método cruza de empresa); livro de pendências que
sobrevive à compactação da conversa; teste de regressão obrigatório em todo conserto; e um relógio único para tudo que
é agendado.

Este repositório é uma **vitrine, não código aberto**: todos os direitos reservados. Os exemplos são pequenos e
genéricos, reescritos a partir do sistema de produção, sem nenhum dado de cliente. Contato pelo site
[jgmtech.com.br](https://jgmtech.com.br).
