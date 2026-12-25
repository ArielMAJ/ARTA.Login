# Architecture

From the outside to the inside, in the levels of the [C4 model](https://c4model.com). A change that makes one of these
diagrams wrong also changes the diagram, in the same pull request.

Any project can use it. [EdgeSimPy.WEB](https://github.com/ArielMAJ/EdgeSimPy.WEB.Sys/blob/main/docs/architecture.md) is one of them.

## 1. Context

```mermaid
flowchart LR
    person(["Person"]) -->|uses| project["Project<br/><i>its app and server</i>"]
    project -->|"logins and accounts, with the key of the project"| sso["ARTA.SSO<br/><i>FastAPI, this repository</i>"]
    sso --> database[("PostgreSQL<br/><i>accounts</i>")]
    sso --> redis[("Redis<br/><i>logins and counts of attempts</i>")]
    sso -->|"links to confirm and reset"| notifications["ARTA.Notifications"]
    person -->|"ARTA account"| site["Site of the ARTA account<br/><i>this repository, with SITE_URL</i>"]
    site --> database
    site --> redis
    site --> notifications
```

The API only answers to servers with a key. The site is open to everyone, so it runs apart and has nothing of the API.

Each app of the database has its own accounts, and the token of one app doesn't work in another. The accounts
that are of no app are ARTA accounts. The projects of the settings, from before the apps, also use them.

## 2. Components

```mermaid
flowchart TD
    request(["Request"]) --> size["SizeLimitMiddleware"]
    size --> projects["projects<br/><i>which app or project has this key, and its types of login</i>"]
    projects --> auth["entrypoints/auth<br/><i>token, logout, verify, emails</i>"]
    projects --> users["entrypoints/user, user_types"]
    auth --> limits["rate_limits"]
    users --> limits
    auth --> authService["AuthService<br/><i>passwords and tokens</i>"]
    users --> authService
    auth --> links["EmailLinkService<br/><i>links that work once</i>"]
    users --> userService["UserService"]
    authService --> sessions["SessionService<br/><i>which logins work</i>"]
    links --> notificationService["NotificationService"]
    authService --> database[("PostgreSQL")]
    userService --> database
    links --> database
    sessions --> redis[("Redis")]
    limits --> redis
    notificationService --> notifications["ARTA.Notifications"]
```

The site has the same services, with pages in the place of the entrypoints:

```mermaid
flowchart TD
    request(["Form"]) --> size["SizeLimitMiddleware"]
    size --> protect["site/app<br/><i>is it from the site itself? too many? and the headers</i>"]
    protect --> routes["site/routes<br/><i>the login is in a cookie</i>"]
    routes --> services["AuthService, UserService, EmailLinkService"]
    routes --> pages["site/pages<br/><i>language, words and templates</i>"]
```

The token of a link comes after the `#`, which never reaches a server by itself. The page takes it out of the address, and it
is only used when the person presses the button, since the scanners of some mailboxes open every link.

## 3. How a login works

The token (JWT) says who the person is, and Redis says if that login still works. Each project chooses how long it lasts
without use, how long in total, and if an account can have more than one.

```mermaid
sequenceDiagram
    participant Project as Project's server
    participant SSO as ARTA.SSO
    participant Redis
    participant Database as PostgreSQL
    Project->>SSO: email and password
    SSO->>Database: the account
    SSO->>Redis: this is the login of the account now
    SSO-->>Project: token
    Project->>SSO: whose token is this?
    SSO->>Database: does the account still exist, with the same email and password?
    SSO->>Redis: does the login still work? If so, renew it
    alt it works
        SSO-->>Project: the person
    else another login took its place
        SSO-->>Project: 401, "replaced"
    else it ended
        SSO-->>Project: 401
    end
```

Checking and renewing is one operation in Redis, so what ended doesn't come back. Without Redis nobody gets in (503).

## 4. Data

```mermaid
erDiagram
    user_types ||--o{ users : "says what they can do"
    apps |o--o{ users : "are only of"
    apps ||--o{ app_keys : has
    users ||--o{ email_tokens : has
```

| Name in Redis | What it is |
| --- | --- |
| `login:session:{project}:{account}` | Id of the login that works. When the project allows many, the id is also in the name |

The links of the emails are kept as hashes, so nobody can use them by reading the database.

Each account keeps the last language that the person used, for the emails. The projects say it in every request, and can ask for the one of
who they write to.

## 5. From a change to production

```mermaid
flowchart LR
    branch["Branch"] -->|"pull request, tests"| dev
    dev -->|"release pull request, tests with the whole system"| main
    main --> vercel["Vercel"]
    main --> tag["Tag and GitHub release"]
```
