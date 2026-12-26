# ARTA.SSO

One login for any project: accounts, sessions, and emails to confirm an address or choose a new password. Each app has its own key, accounts and types of login.

It is made with FastAPI, Postgres (SQLAlchemy and Alembic) and Redis, which knows which logins still work.

It began from [FastAPI-backend-template](https://github.com/ArielMAJ/FastAPI-backend-template), which is only for starting new services.

How the parts fit together: [docs/architecture.md](docs/architecture.md).

## Installation and Setup

### Prerequisites

These can be installed using package managers like `apt`, `brew`, or `choco`. See the respective websites (or Google Search) for installation instructions.

- Python 3.9+ (required; use `pyenv` for managing Python versions);
- pyenv (optional, for managing Python versions);
- Docker Compose (optional, highly recommended, for easily running database locally);
- Poetry (optional, highly recommended, for dependency management);
- Makefile (optional, highly recommended, for simplified commands);
- Git (optional, for version control).

### Steps

See Makefile for a list of available commands and their descriptions. You can also run `make help` or, optionally just `make`, to see the available commands.

These steps assume you have `make` installed. If you don't have it, copy and run the commands in your terminal instead.

1. **Clone the Repository**

   ```bash
   git clone https://github.com/ArielMAJ/ARTA.SSO.git
   cd ARTA.SSO
   ```

2. **Set Up Environment Variables**

   Copy the example environment file and modify it as needed. If you use docker compose for running the database locally, you can keep the default database values. See [this link](https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/#handle-jwt-tokens) for more information on setting up JWT `SECRET_KEY`.

   ```bash
   cp .env.example .env
   ```

3. **Install Dependencies**

   - Using Poetry:

     ```bash
     make install
     ```

   - Using pip:

     ```bash
     pip install -r requirements.txt
     ```

4. **Database Setup**

   Start the Postgres database using Docker Compose:

   ```bash
   make up-database
   ```

   Run migrations to set up the database:

   ```bash
   make migrate
   ```

5. **Run the Application**

   Start the FastAPI server:

   ```bash
   make run
   ```

   - The FastAPI server will be available at `http://localhost:3000`.
   - API documentation can be accessed at `http://localhost:3000/docs`.

## Apps

Each app has its own key, its own accounts and its own types of login. The same email can have an account in each app, with another password. Nobody sees or changes the accounts of another app, not even an admin.

```bash
python -m src.manage_apps add my-app "My App" https://my-app.example.com password
python -m src.manage_apps methods my-app password google
python -m src.manage_apps new-key my-app
python -m src.manage_apps list
```

- The key is shown only once. The app sends it in the `API-KEY` header, from its server and never from a browser. To change it, `new-key` makes another, and both work meanwhile.
- The types are `password`, `arta`, `google`, `github` and `apple`. `google`, `apple` and `github` need their keys. The app asks which ones to show in `GET /auth/methods`.
- **From the first app on, every request needs a key**, so give it to the server that already uses this one before anything else.

To choose the key before, `make project-key` makes one with its SHA-256, and `add` takes only that: `--key-sha256 ...`.

### Who gets in

Each app chooses, in the backoffice:

- **Who can create an account:** everyone, only the emails in a list, or nobody. Who already has one goes on logging in
- **Who can log in:** everyone with an account, or only the emails in that same list. Who leaves the list is out in the next request
- **How many accounts** it can have, and **how many people** can be logged in at the same time. Someone counts until they log out, or the login ends without use

The refusals are a 403, with `registration_closed`, `not_invited`, `accounts_full`, `not_allowed` or `too_many_people` in `detail[0].type`, for the app to explain. `GET /auth/methods` also says in `registration` when not everyone can create an account. An app that only asks who the person is, with no accounts here, keeps its own logins: the page of the ARTA account applies the lists and the number of accounts, and nobody can count who is logged in there.

### From the backoffice

[ARTA.Backoffice](https://github.com/ArielMAJ/ARTA.Backoffice.WEB) creates and changes the apps too, by `/projects`. It has a key that no app has, and here there is only its SHA-256, in `ADMIN_KEYS_SHA256`. Without it, nobody gets in there. Whoever has that key changes every app, so only the server of the backoffice does.

The list of apps of the ARTA account shows it apart, and only to the accounts in `ADMIN_IDS`, the same ids as in the server of the backoffice. Without them, nobody sees it there. It only hides the link: who gets in is decided by the backoffice.

## The site of the ARTA account

The accounts that are of no app are ARTA accounts. Their pages are in `src/site`: sign up, log in, confirm the email, choose a new password, change the name and the password, and the apps that accept the account. In English, Portuguese and Spanish, light and dark.

With `SITE_URL`, this service has only those pages, and nothing of the API. So the site and the API run apart, with the same database, Redis and `SECRET_KEY`, and only the site is open to everyone:

```bash
SITE_URL=http://localhost:3000 make run
```

- Register the first app before opening the site. Until then, the accounts of the projects in the settings are of no app, so they would open it too.
- `/privacy` says what is kept and why. `SITE_CONTACT` is the email that answers for it. Change that page together with what it describes.
- `/account` changes the name, and the password with the current one. A new password logs out every other device and is told by email.
- `/delete-account` deletes the account at once, with the password. The apps keep what they have.
- `SITE_URL` is also where the links of its emails go, so ARTA.Notifications has to accept that address.
- The login is in a cookie that scripts can't read, and only forms of the site itself are accepted.

### Continue with ARTA

Other apps log people in with the ARTA account by OpenID Connect: authorization code, always with PKCE (`S256`). Any library works, with the address of the site. It finds the rest in `/.well-known/openid-configuration`.

```bash
python -m src.manage_apps methods my-app password arta
python -m src.manage_apps redirects my-app https://my-app.example.com/login/arta com.example.myapp:/login
python -m src.manage_apps login-url my-app https://my-app.example.com/login/arta
```

- `client_id` is the id of the app, and `client_secret` is its key. An app of a phone has no secret: its address begins with a domain of who made it, as in `com.example.myapp:/login`.
- The answer only goes to the addresses of `redirects`, which have to be exactly the same.
- `sub` says who the person is, and never changes. Never use the email for that, as it can pass to someone else.
- Scopes: `openid`, `profile` (name and language) and `email`. The email is always confirmed before the person goes to the app.
- The person agrees once for each app. `prompt` and `max_age` work as in the standard.
- `login-url` is the page of the app that sends the person here. The list of apps of the site opens it, and so does the link of an email in another device.
- Logging out of the ARTA account doesn't log out of the apps, which have their own sessions.
- The keys that sign the answers are made by the service and change every 90 days. There is nothing to configure.

#### An account of the app, opened with the ARTA account

An app that keeps its accounts here doesn't need a library. Its server sends the code to this service, with the key of the app, and gets a login like the one of a password. `ARTA_SITE_URL` has to be set here.

| Endpoint | What |
| --- | --- |
| `GET /auth/methods` | With `arta`, `google`, `apple` and `github`, where to send the person and the `client_id` |
| `POST /auth/external/open` | With `code`, `code_verifier` and `redirect_uri`. Answers with a token, or says what is `missing` and gives a `ticket` |
| `POST /auth/external/create` | `missing: "account"`: creates it, with the `ticket`. `is_email_sent` says if the link to confirm it went out |
| `POST /auth/external/connect` | `missing: "password"`: the email already has an account in the app. `ways` says how to show that it is theirs. Connects both, with the `ticket` and one proof: `password`, `email_code`, or `login` with the answer of a login that already opens it (`code`, `code_verifier`, `redirect_uri`) |
| `POST /auth/external/code` | Sends the code of `email_code` to the email of the account, with the `ticket` |
| `GET /auth/external`, `POST /auth/external/disconnect` | What is connected to the account that is logged in. Each one can be disconnected while the account has another way in: a password, or another one that is on in the app. The last one answers 409 (`only_login`) |

- `open` with a login in the request connects the other account to it.
- An email alone never opens an account that already exists.
- `ways` can be `password`, `email`, and `arta`, `google`, `apple` or `github`, which already open the account. They are only said to who surely has that email.
- A code only works with the ticket that asked for it, once, and with few tries.
- When nobody had confirmed the email of the account, connecting with a code, or choosing a password by email, takes out what opened it before. So nobody can make an account to wait for the owner of the email.
- The owner is told by email (`login-connected`) each time that something is connected.
- An account created this way has no password until the person chooses one, by asking to reset it.

#### Google, Apple and GitHub

The same three endpoints open an account of the app with Google, Apple or GitHub. The app sends the person to the `authorize_url` of each one, as with ARTA, and the answer comes back to the same address, with a `code` for `POST /auth/external/open`. The person goes straight there, without a page of this site, and without an ARTA account.

They only know this site, so each one is set up **once for every app**. The site has all of the keys. The API only has `GOOGLE_CLIENT_ID`, `APPLE_CLIENT_ID` and `GITHUB_CLIENT_ID`, which are public, to say to the backoffice that they can be turned on:

| Setting | Where it comes from |
| --- | --- |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | [Google Cloud](https://console.cloud.google.com/auth/clients), a client of the type "Web application" |
| `APPLE_CLIENT_ID` | [Apple Developer](https://developer.apple.com/account/resources/identifiers/list/serviceId), a Services ID with "Sign in with Apple". It isn't the id of an app of a phone |
| `APPLE_TEAM_ID` | The Team ID of the membership |
| `APPLE_KEY_ID`, `APPLE_PRIVATE_KEY` | A key with "Sign in with Apple": its id, and what is inside the `.p8` file |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | [GitHub](https://github.com/settings/developers), an OAuth app, and not a GitHub App |

The addresses to register there, with `SITE_URL` in the beginning, are `/external/google/callback`, `/external/apple/callback` and `/external/github/callback`. Then each app turns them on in the backoffice, with the address that the answer goes to.

- Apple has no secret that expires: this service signs one for each request.
- Apple only says the name the first time, and can hide the email. To write to the hidden ones, register the address that sends the emails in "Sign in with Apple for Email Communication".
- GitHub signs nothing, so the site asks it who the person is, with a token that it uses once and doesn't keep. Only the main email counts, and only if it is verified there.
- An address that isn't of Google, nor of a company there, begins without being confirmed, as it could be of someone else by now. The same goes for every address that comes from GitHub.
- A person can have more than one of them in the same account.

## Projects in the settings

The way from before the apps, which still works. Use an app for new ones.

One login service for many projects. The accounts are the same in all of them, and each project has its own key and logins:

1. `make project-key` makes the key. The project sends it in the `API-KEY` header, from its server and never from a browser.
2. `PROJECTS` registers it here, with the SHA-256 of the key:

   ```json
   [{"id": "finances", "keys_sha256": ["..."], "app_url": "https://finances.example.com"}]
   ```

| Setting | What | Default |
| --- | --- | --- |
| `id` | Goes in the tokens, so that one project doesn't accept the tokens of another | |
| `keys_sha256` | More than one while a key is being changed | |
| `idle_minutes` | A login ends after this long without use | 30 |
| `max_minutes` | And this long after it started, even if used | 480 |
| `one_login` | A new login ends the one that the account had in this project | `true` |
| `app_url`, `notifications_api_key` | Where the links of the emails go, and the key of this project in ARTA.Notifications | `APP_URL`, `NOTIFICATIONS_API_KEY` |

Without `PROJECTS` there is only one project, which needs no key.

## Sessions

The token says who the person is, and Redis (`REDIS_URL`) says in every request if that login still works:

- When it ended because of a new one, the answer is a 401 with `"type": "replaced"`, so that the app can say why.
- `POST /auth/logout` ends it. A new password, a new email and deleting the account end the logins of every project.
- Redis also counts the tries, so the limits are the same for any number of instances. Between two emails of the same kind that someone asks for there is at least one minute (`EMAIL_WAIT_SECONDS`), except when the last one could not be sent. The answer is a 429 with `"type": "email_too_soon"` and `Retry-After`. This service keeps nothing between requests.
- Without Redis nobody gets in (503). `GET /ready` says if it works, so check it after connecting one. On a server, use one with TLS (`rediss://`).

## Emails

When an email can't be sent, the answer is a 503 with the type `email_not_sent`, for the app to say it. A new account is created anyway, and answers with `is_email_sent: false`. Asking for a new password gives that error only when ARTA.Notifications doesn't answer, which is checked before looking for the account. A failure after that only goes to the log, as saying it would show who has an account.

One key sends the emails of every app of the backoffice, each with its own name and address. For that, the project of the key has to be in the `SPEAK_FOR_APPS` of ARTA.Notifications.

Optional. With [ARTA.Notifications](https://github.com/ArielMAJ/ARTA.Notifications) running and the last settings of `.env.example`, people confirm their emails and can choose a new password:

| Endpoint | What |
| --- | --- |
| `POST /auth/email-confirmation` | Sends another link to confirm. New accounts get the first one by themselves |
| `POST /auth/email-confirmation/confirm` | Confirms, with the token of the link |
| `POST /auth/password-reset` | Sends a link. The answer never says if the account exists |
| `POST /auth/password-reset/confirm` | Changes the password, and ends every session |

- The links open `APP_URL`, at `/confirm-email#token=...` or `/reset-password#token=...`. The page sends the token back here.
- The emails are in the language of `Accept-Language`, which the project sends with what the person is using. Without it, they are in the last one that the person used, in any project.
- `POST /user/languages` with `{"emails": [...]}` says the language of each person, to write to them. It needs a login, and is `null` when it isn't known.
- A link works once, for 24 hours to confirm and 1 hour to reset. Asking for another one cancels it.
- `GET /user/me` says if the email is confirmed. Deciding what that changes is up to each app.

On Vercel, each new version updates the database by itself before its first request. Only in production and in the `dev` branch: the previews of other branches can share the database of production, so they never change it.

### Emails to who takes care of the platform

They go to the `REPORTS_TO` of [ARTA.Notifications](https://github.com/ArielMAJ/ARTA.Notifications). `GET` and `PUT /alerts` show, turn on and turn off each kind, with the key of the backoffice:

- `signups`: each new account, with who it is, the app, how the person registered, and from where
- `limits`: an app reached its limit of accounts, or of people logged in at the same time. At most once a day for each limit, and changing the limit counts as another one. It uses the counts that a sign-up and a login already make, so it costs nothing while there is room

Nobody waits for them. On Vercel they go out after the answer (`wait_until`), and elsewhere before it. They aren't tried again.

The server of an app sends who the person is, encoded as in an address: `X-Person-IP`, `X-Person-Location` and `X-Person-Device` (the `User-Agent`). Without them, the email says that they aren't known. Nothing fails because of these emails.

## Testing

Running automated tests, and then the ones that open the site in Chromium (`playwright install chromium`):

```bash
make test
pytest tests/browser
```

GitHub checks every pull request. Each run of **Tests** shows a report with the quality of the code (Ruff) and how much of it the tests cover. **Security** looks for secrets and known vulnerabilities, and what **CodeQL** finds is in the Security tab.

## Writing your own code

You can use this repository as a template for your own projects. You can start by modifying the existing code or adding new files as needed, using the existing ones as example or reference of how to structure your code. Make sure to try to follow the same folder/file structure and conventions to keep the codebase clean and organized.

---

Pre-commit hooks are set up to run automatically before each commit. They will check for code formatting, linting, and other issues. You can also run them manually with:

```bash
make pre-commit
```

---

For changes to the database, you can follow these steps:

1. Make changes to the database models in `src/database/models`.
2. Make sure new models are imported in `src/database/__init__.py`.
3. Create a new revision:
   ```bash
   make revision
   ```
4. Check the new revision file created in `src/database/alembic/versions` and make sure it reflects the changes you expect.
5. Apply the migration to your database (the database needs to be running and available):
   ```bash
   make migrate
   ```

You can also undo the last migration with:

```bash
make downgrade
```

## Deployment

This template is set up to be easily deployed to Vercel. Vercel provides easy, free, deployment/hosting of web applications and databases. You can also setup the database with a couple click and it should be just a matter of just setting up the environment variables in the Vercel dashboard and deploying the application with a few clicks.

## Contributing

Feel free to contribute to this project. You can open issues for bugs or feature requests, and submit pull requests for improvements or fixes. Make sure to follow the existing code style and conventions. Also, make sure to run the pre-commit hooks before submitting a pull request. If you have any questions, feel free to ask.
