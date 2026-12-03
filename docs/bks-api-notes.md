# BKS Trade API notes (from https://trade-api.bcs.ru/)

Checked on 2026-12-03 via official docs.

## Auth
- `POST https://be.broker.ru/trade-api-keycloak/realms/tradeapi/protocol/openid-connect/token`
- Content-Type: `application/x-www-form-urlencoded`
- Body:
  - `client_id`: `trade-api-read` (read-only) or `trade-api-write`
  - `refresh_token`: refresh token from BCS web cabinet
  - `grant_type`: `refresh_token`
- Response: `access_token`, `expires_in` (24h), `refresh_expires_in` (90d), `refresh_token`, `token_type=bearer`, `scope`, etc.

## Portfolio
- `GET https://be.broker.ru/trade-api-bff-portfolio/api/v1/portfolio`
- Bearer auth.
- Returns array of positions; observed fields in schema: `type`, `account`, `exchange`, `ticker`, `displayName`, `baseAssetTicker`, `currency`, `upperType`, `instrumentType`, `term`, `quantity`, `locked`, `balancePrice`, `currentPrice`, `balanceValue*`, `currentValue*`.

## Limits
- `GET https://be.broker.ru/trade-api-bff-limit/api/v1/limits`
- Bearer auth.
- Response contains `depoLimit`, `futureHolding`, `moneyLimits`, `futuresLimits`.
- `depoLimit` includes ticker/classCode/exchange/averagePrice/quantity{type,value}/quantityBatch{type,value}/instrumentType/loadDate/locked* fields (observed partially).

## Non-trade operations
- `POST https://be.broker.ru/trade-api-bff-nontrade-operations/api/v1/operations/search?page=&size=`
- Bearer auth.
- Body: `operationTypes`, `statuses`, `startDateTime`, `endDateTime`, `isins`, `tickers`, `currencies`.
- Operation types include `BondPayingOff`, `BondPartRepayment`, `BondFullRepayment`, `Dividend`, etc. Useful for coupon/amortization fact.

## Trades
- `POST https://be.broker.ru/trade-api-bff-trade-details/api/v1/trades/search?page=&size=&sort=`
- Bearer auth.
- Body: `side`, `tradeNums`, `orderNums`, `tickers`, `classCodes`, `startDateTime`, `endDateTime`.
- Docs note: returns trades since 26.01.2026, max 1000 last trades.

## Implementation notes
- Use read-only token for this product.
- Store refresh token encrypted; cache access token until expiry.
- Map BKS fields defensively; schema may evolve.
- Confirm moneyLimits field names against real response before using cash in production calculations.
