# Books

A small book catalog: scan a book's barcode with an iPhone and it is in your books, with details and
cover. On a computer, browse, search and sort them.

- Every user has their own library. Book details are shared, so each ISBN is looked up online only once.
  Books are added by ISBN, scanned or typed. Only admins can change a book or add one that no catalog knows, in
  `/admin/`. The ISBNs of such books are in the error log.
- Details come from Open Library and, with an API key, Google Books. Their complete answers are kept in `Book.api_data`.
- Scanning adds a book without a question and offers to undo it. To find books with doubtful details, filter by "needs
  check" in `/admin/`.
- If an online catalog doesn't answer, the book is added with what the others know. Opening it, or the library, asks
  again later and fills the gaps.
- The page of a book has its ISBN in the address and can be shared: everybody can open it, and add the book after
  logging in. It never tells who else has the book. An ISBN that nobody has added yet is "not found".
- Everything but the homepage, the privacy note and those pages needs a login. Anybody can create an account with an
  email address, which is also the login. The link in the email confirms the address and lets the user choose a
  password. A forgotten password works the same way, so accounts made in `/admin/` need an email address too. One
  address gets at most five links a day. Each of the two gunicorn workers counts for itself, and from zero after a
  restart.

## Set up

```bash
python3.13 -m venv ~/Downloads/env/books
~/Downloads/env/books/bin/pip install -r requirements.txt -r requirements-dev.txt
psql -h 127.0.0.1 -d postgres -c "CREATE ROLE books_admin LOGIN CREATEDB" -c "CREATE DATABASE books OWNER books_admin"
export BOOKS_DEBUG=1
~/Downloads/env/books/bin/python manage.py migrate
~/Downloads/env/books/bin/python manage.py createsuperuser
```

## Run

On the Mac: `BOOKS_DEBUG=1 ~/Downloads/env/books/bin/python manage.py runserver`

On an iPhone on the same Wi-Fi: `dev/https.sh`, then open the address it prints. iPhones only allow live camera access
on secure pages, so the script creates a certificate in `.certs/`. Safari warns about it. To avoid the warning, and to
test from the Home Screen, send `.certs/authority.crt` to the phone, install it and trust it in Settings. It can only
vouch for this Mac and expires after 60 days. Remove the profile after testing.

Tests: `BOOKS_DEBUG=1 ~/Downloads/env/books/bin/python manage.py test`

## Settings

Read from the environment or, on the server, from Oracle Cloud instance metadata.

| Name | Meaning |
|---|---|
| `BOOKS_DEBUG` | `1` for local runs. Off by default |
| `BOOKS_SECRET_KEY` | Required when debug is off |
| `BOOKS_ALLOWED_HOSTS` | Comma-separated host names |
| `BOOKS_DB_NAME`, `BOOKS_DB_USER`, `BOOKS_DB_PASSWORD`, `BOOKS_DB_HOST` | PostgreSQL. Local defaults need no password |
| `BOOKS_MEDIA_ROOT` | Where covers are kept. Default: `media/` in the checkout. Back it up with the database |
| `BOOKS_GOOGLE_BOOKS_API_KEY` | Optional. Without it only Open Library is asked |
| `BOOKS_EMAIL_HOST_USER`, `BOOKS_EMAIL_HOST_PASSWORD` | Mailgun login for `info.mkeda.me`. Local runs print emails instead |

## Later

- A "Delete my account" button. Until then an admin deletes accounts in `/admin/`, which also deletes the library.

## First deployment

Books follows the other apps, except where its files say why not. Don't copy another site's nginx file: it would break the
scanner and the login. The nginx and supervisor files are in `deploy/` on the Mac. As with the other apps, they are not in
git, so copy them to the server by hand. In this order:

1. **Repositories.** Bitbucket `voron-raven/books` with the same webhook as the others, GitHub `mikekeda/books` as the
   mirror. Push `main`.
2. **Settings**, in the VM's Oracle metadata: `BOOKS_SECRET_KEY` (at least 50 random characters), `BOOKS_DB_NAME`,
   `BOOKS_DB_USER`, `BOOKS_DB_PASSWORD`, `BOOKS_GOOGLE_BOOKS_API_KEY`, `BOOKS_EMAIL_HOST_USER` and
   `BOOKS_EMAIL_HOST_PASSWORD`. No `BOOKS_DEBUG`. Use a second Google key for the server, restricted to the Books API
   and its address. `oci compute instance update --metadata` **replaces** the settings of all apps, so save the current
   ones first, and send them together with the new ones:

   ```bash
   (umask 077; oci compute instance get --instance-id <id> --query data.metadata > ~/vm-settings-before.json)
   # Write the old and new settings to ~/vm-settings-new.json, and check that none is missing.
   oci compute instance update --instance-id <id> --metadata "file://$HOME/vm-settings-new.json" --query 'data."lifecycle-state"'
   ```

   Both files hold the passwords of all apps. Delete them afterwards.
3. **Database**, with `sudo -u postgres psql`. Jenkins tests in a database of its own:

   ```sql
   CREATE ROLE books_admin LOGIN PASSWORD '…';
   CREATE DATABASE books OWNER books_admin;
   CREATE ROLE build_books_admin LOGIN CREATEDB PASSWORD '…';
   CREATE DATABASE build_books OWNER build_books_admin;
   ```

   To take the books along from the Mac, restore a dump of its `books` database now, before anything migrates.
4. **Checkout and folders**, as `debian`:

   ```bash
   umask 002
   git clone git@ssh.bitbucket.org:voron-raven/books.git /home/debian/sites/books
   cd /home/debian/sites/books
   git config core.sharedRepository group
   git remote add github git@github.com:mikekeda/books.git
   python3.13 -m venv /home/debian/env/books
   /home/debian/env/books/bin/pip install -r requirements.txt
   sudo install -d -o debian -g sites -m 2775 /home/debian/log/books
   sudo install -d -o www-data -g sites -m 2775 media
   ```

   gunicorn's user has to be able to save covers. After copying `media/` from the Mac, run
   `sudo chown -R www-data:sites media`. Then check that Jenkins can deploy: `sudo -u jenkins git pull origin main`.
5. **Address.** DNS record for `books.mkeda.me`, then the certificate with certbot, then `deploy/nginx.conf` as
   `/etc/nginx/sites-available/books.conf`, linked into `sites-enabled/`. Run `sudo nginx -t` before reloading, because
   all sites share this nginx.
6. **Process.** `deploy/supervisor.conf` as `/etc/supervisor/conf.d/books.conf`, then `supervisorctl reread` and
   `supervisorctl update`. It only starts to work with the first build.
7. **Dashboard**, in the `admin` database. It needs the virtualenv from step 4, and drops builds of apps it doesn't know:

   ```sql
   INSERT INTO repos (title, name, url, codacy, processes)
   VALUES ('Books', 'books', 'https://books.mkeda.me', '<address of the Codacy grade badge>', '{t}');
   ```
8. **Jenkins.** Save two credentials of the kind "Secret text": the password of `build_books_admin` with the ID
   `db-pass-books`, and Codacy's project token with the ID `codacy-books`. Copy the job `Jess_blog`, name it `Books`,
   and change:

   - Repository: `git@ssh.bitbucket.org:voron-raven/books.git`. The `https` address only works for public repositories.
   - Bindings: `db-pass-books` and `codacy-books` instead of `db-pass-jess` and `codacy-jess`.
   - The two build steps. The two steps after the build stay as they are.

   Step 1, the tests:

   ```bash
   curl -X POST --header "Authorization: $ENDPOINT_AUTHORIZATION" https://admin.mkeda.me/api/build/$JOB_NAME/$BUILD_NUMBER/STARTED

   export BOOKS_DEBUG="True"
   export BOOKS_DB_NAME="build_books"
   export BOOKS_DB_USER="build_books_admin"
   export BOOKS_DB_PASSWORD="$BUILD_DB_PASSWORD"

   [ -d env ] || python3.13 -m venv env
   . env/bin/activate
   pip install -r requirements.txt
   pip install -r requirements-dev.txt
   python manage.py migrate
   python manage.py jenkins -v 2 --enable-coverage --pep8-exclude migrations --pep8-max-line-length 120 --pylint-rcfile .pylintrc
   wget -qO - https://coverage.codacy.com/get.sh | bash /dev/stdin report -r reports/coverage.xml
   ```

   Push to GitHub before Bitbucket, which starts the build. Codacy reads the code from GitHub, and shows the coverage
   only of commits that it has analysed.

   Step 2, the deployment. Unlike in the other jobs, nothing deletes the old styles first, because pages that are open
   still use them. Without `collectstatic` every page fails. Never add `git clean -x`: it would delete the covers.

   ```bash
   cd /home/debian/sites/books
   git pull origin main
   . /home/debian/env/books/bin/activate
   pip install -r requirements.txt
   python manage.py migrate
   python manage.py collectstatic --noinput
   supervisorctl -c /home/debian/config/supervisord.conf restart books
   curl -fsS --retry 5 --retry-delay 2 -o /dev/null https://books.mkeda.me/login/
   ```
9. **First login.** `/home/debian/env/books/bin/python manage.py createsuperuser`, unless the accounts came along in
   step 3. Then scan a book with the iPhone.

Errors are in `/home/debian/log/books/error.log`. To go back to an older version, revert the commit and deploy. If that
crosses a migration, first run `migrate catalog <number before it>` with the new version.

The nightly backup includes the database, but not `media/`. Without a copy of that folder, photographed covers are lost
if the disk fails.

## Vendored files

`static/catalog/vendor/` holds [barcode-detector](https://github.com/Sec-ant/barcode-detector) 3.2.6 and the decoder from
[zxing-wasm](https://github.com/Sec-ant/zxing-wasm) 3.1.9, both MIT. Update them together: each barcode-detector release
needs the exact zxing-wasm version named in its `package.json`.
