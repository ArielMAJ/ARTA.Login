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
    sso -->|"links to confirm and reset, new accounts, limits reached"| notifications["ARTA.Notifications"]
    person -->|"ARTA account"| site["Site of the ARTA account<br/><i>this repository, with SITE_URL</i>"]
    site --> database
    site --> redis
    site --> notifications
    site -->|"who is this person?"| providers["Google, Apple and GitHub"]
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
    users --> signupService["SignupService<br/><i>tells about each new account</i>"]
    authService --> sessions["SessionService<br/><i>which logins work</i>"]
    links --> notificationService["NotificationService"]
    authService --> database[("PostgreSQL")]
    userService --> database
    links --> database
    sessions --> redis[("Redis")]
    limits --> redis
    notificationService --> notifications["ARTA.Notifications"]
    signupService --> ownerService["OwnerService<br/><i>emails to who takes care of it, after the answer</i>"]
    userService --> limitService["LimitService<br/><i>an app is full</i>"]
    sessions --> limitService
    limitService --> ownerService
    ownerService --> notifications
```

Who the person is (address, place and device) comes from the server of the app, in headers of its own, or from Vercel in the site. It only goes in the email about the new account, and isn't kept.

`LimitService` tells when an app reaches its limit of accounts or of people logged in. The sign-up and the login already count when there is a limit, so only the one that takes the last place, or is refused, calls it. Redis remembers for a day what was told.

Both hand the email to `afterwards`: on Vercel, the person gets the answer and the function goes on only until the email is sent. It is part of that request, and no worker or schedule stays running. The backoffice turns each kind off (`switches`).

The site has the same services, with pages in the place of the entrypoints:

```mermaid
flowchart TD
    request(["Form"]) --> size["SizeLimitMiddleware"]
    size --> protect["site/app<br/><i>is it from the site itself? too many? and the headers</i>"]
    protect --> routes["site/routes<br/><i>the login is in a cookie</i>"]
    routes --> services["AuthService, UserService, EmailLinkService"]
    protect --> openid["site/openid<br/><i>login of other apps</i>"]
    protect --> external["site/external<br/><i>going to Google, Apple or GitHub, and back</i>"]
    external --> provider["provider_service<br/><i>their keys and signatures</i>"]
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

### With the ARTA account, in another app

```mermaid
sequenceDiagram
    actor Person
    participant App as Server of the app
    participant Site as Site of the ARTA account
    participant Redis
    Person->>App: Continue with ARTA
    App-->>Person: go to the site, with a challenge
    Person->>Site: /oauth/authorize
    Site->>Redis: which app is waiting, and where the answer goes
    opt what is missing
        Site-->>Person: log in, confirm the email, agree
    end
    Site->>Redis: a code that works once, for 1 minute
    Site-->>Person: go back to the app, with the code
    Person->>App: the code
    App->>Site: /oauth/token, with the code, its secret and what solves the challenge
    Site->>Redis: take the code
    Site-->>App: who the person is, signed
```

### With Google, Apple or GitHub

```mermaid
sequenceDiagram
    actor Person
    participant App as Server of the app
    participant Site as Site of the ARTA account
    participant Provider as Google, Apple or GitHub
    participant SSO as ARTA.SSO
    Person->>Site: /external/google, with the challenge of the app
    Site-->>Person: go there, with a cookie of who began it
    Person->>Provider: logs in
    Provider-->>Person: go back to the site, with a code
    Person->>Site: /external/google/callback
    Site->>Provider: the code, with the keys
    Provider-->>Site: who it is
    Site-->>Person: go back to the app, with another code
    Person->>App: the code
    App->>SSO: /auth/external/open, with what solves the challenge
    alt it already opened an account of this app
        SSO-->>App: token
    else the email has an account here
        SSO-->>App: write its password, once
    else
        SSO-->>App: a new account can be made
    end
```

Only the site has the keys of Google, Apple and GitHub, and what they answer never leaves it. Google and Apple sign their answer. GitHub gives a
token, and the site asks it who the person is, once. Apple answers with a form of its own site, so
that is the only form from outside that is accepted, and only with the cookie.

### Codes

A code used twice means that someone else has it, so what it opened stops working. Another browser can't go on with a login
that it didn't begin: it goes to the app, which begins again.

## 4. Data

```mermaid
erDiagram
    user_types ||--o{ users : "says what they can do"
    apps |o--o{ users : "are only of"
    apps ||--o{ app_keys : has
    users ||--o{ email_tokens : has
    users ||--o{ consents : gave
    apps ||--o{ consents : received
    signing_keys
    users ||--o{ identities : "opened with"
    apps ||--o{ identities : "in this app"
    apps ||--o{ app_changes : "what the backoffice changed"
    users |o--o{ app_changes : did
```

| Name in Redis | What it is |
| --- | --- |
| `login:session:{project}:{account}` | Id of the login that works. When the project allows many, the id is also in the name |
| `login:online:{project}` | Which accounts have a login that works, and until when, to count them |
| `login:flow:{hash}` | An app that waits for a person who is logging in, for 24 hours |
| `login:code:{hash}`, `login:used:{hash}` | What a code is worth, for 1 minute, and what it opened |
| `login:external:{hash}` | An app that waits for Google, Apple or GitHub, for 10 minutes |
| `login:someone:{hash}` | Who Google, Apple or GitHub said that it is, for 1 minute |
| `login:ticket:{hash}` | An account of ARTA, Google, Apple or GitHub that waits for the password of the account of the app, for 10 minutes |
| `login:access:{hash}` | Lets an app ask who the person is, for 10 minutes |

`signing_keys` has the private keys encrypted with a key that comes from `SECRET_KEY`. If it changes, new ones are made.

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
