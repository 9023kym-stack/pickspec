# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

static HTML/CSS/JS (no framework) — user-specified. Files: index.html, style.css, app.js. All colors, fonts, radii live as `:root` CSS variables in style.css.

## Users

20s living alone (자취생) who don't know electronics specs. They describe what they want in everyday words ("고양이 키워요", "가벼운 노트북") and need a trustworthy buying shortlist from the used market. Used on phone and laptop roughly equally.

## Product Purpose

PickSpec is a purchase agent: it turns a casual request into an order spec, searches real used listings (번개장터), verifies them against official specs, and recommends up to three with reasons. Success: the user can pick a listing and message the seller with confidence without learning specs.

## Positioning

Every recommendation is backed by a per-condition check (met / unmet / unknown) against official specs, plus market-price context from the current listings — not a generic "best of" list.

## Capabilities and Constraints

- Chat in, results board out. Agent takes 20–40 s per search.
- app.js exposes the render contract: addMessage, setLoading, renderSpec, renderMarket, renderCards, renderMore; onSend / onMore are the only swap points for the future agent server.
- Badge strings (종합 추천 / 가성비 / 거래 편의 …) come from the server verbatim.
- Status must be readable as text, not color alone.

## Brand Commitments

Name: 픽스펙 (PICKSPEC, Korean name first). Slogan: 잘 몰라도, 잘 살 수 있도록. (일상의 언어와 전문 지식을 연결하는 AI 구매 에이전트) Voice: friendly and dependable, not too playful. Korean UI, Korean typeface.

## Evidence on Hand

No real listings, photos, or testimonials yet. Demo data is mock and must stay labeled as example data; no invented user counts or accuracy claims.

## Product Principles

1. Evidence before enthusiasm: the condition checks are the most prominent proof on a card.
2. Plain words over specs: say what a spec means for the user's life.
3. Honest uncertainty: "확인 불가" and "추정" are first-class, never hidden.
4. Ready to act: copyable seller questions and a direct link close every recommendation.

## Accessibility & Inclusion

Status conveyed with text + icon + color; keyboard operable chat (Enter to send); WCAG AA contrast.
