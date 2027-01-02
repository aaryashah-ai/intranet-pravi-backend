# Plan: from hired candidate to employee with access

> **Status, 31 December 2026, version 9:** forms are templates, any number of them, and a form can be changed for one person only, see section 9.1. Steps 1 to 4 are built and work in practice mode, see section 15. The Google account is made **before** the verification. Nothing is live.
> It covers both repositories: `intranet-pravi-backend` and `intranet-pravi` (frontend).
>
> [ONBOARDING_FORM_DEMO.html](ONBOARDING_FORM_DEMO.html) is the first draft of the form. The real one now opens inside the intranet.

**Decided on 31 December 2026**

| Topic | Decision |
|---|---|
| Forms | **Two of our own:** personal details and documents. HR, or anybody given the access, can edit both |
| Documents | Stored in **Amazon S3**, encrypted. See section 13 |
| Start | After "They accepted", HR chooses **Start onboarding** or **Did not join** |
| Accounts | The Google account is made **when the onboarding starts**. The new joiner signs in with it and sees only the forms |
| Access | The whole intranet opens **after HR has verified** the forms. Until then they see "Verification pending" |
| Where it is real | **Only in production, after you say go.** Staging and local show pop-ups of what would have happened. See section 2 |
| Who creates Google accounts | Trusted HR, with one button in the intranet. No Google super admin needed each time. See section 3 |

## 1. The flow in short

1. A candidate accepts the offer. HR presses **They accepted** in the ATS.
2. The candidate now has two buttons: **Start onboarding** and **Did not join**.
3. **Start onboarding** opens a pop-up with the option **Create a Google account**. The system makes the account.
4. An email goes to the private address: the new company address and how to sign in.
5. The new joiner signs in to Google, then to the intranet. They see **only the forms that HR added for them**, such as personal details and documents.
6. They send the forms. From now on they see **Verification pending**, and HR gets a message.
7. HR checks every line. Something wrong goes back with a reason, and only that has to be done again.
8. HR presses **Verify**. The employee record is made from the answers, and the new joiner sees the intranet like everybody else.
9. The candidate counts as joined by itself once HR has verified the forms and the joining date has come. There is no button for it.

**"Accepted", not "offered":** somebody who was only offered the job can still say no. We should not ask for a PAN card or bank details before that.

## 2. Staging practises, production does it for real

**Nothing real happens on staging or on a local computer.** The same screens and the same steps run there, but where production would create or send something, staging
shows a pop-up that says what would have happened. Real accounts are made only in production, and only after you say **go**.

### 2.1 What happens where

| Step | Staging and local: practice | Production: live |
|---|---|---|
| Google account | Pop-up: "Google account would be created". **Not made** | Made at Google |
| Intranet login, for the forms only | **Made, in the test database** | Made |
| Email with how to sign in | Pop-up. **See it as the new joiner** opens the page behind it | Sent |
| First password | An invented one is shown | The real one, once |
| Signing in | From the list on the staging sign-in page | With Google |
| Forms, uploads, HR's check | Work completely. Use invented data only | Same |
| Files | Encrypted, in the test database | Encrypted, in S3 |
| **Verify** | Employee record **made in the test database**, and the intranet opens. The email is a pop-up | Same, and the email is sent |
| Did not join | The login closes | The login closes and the Google account is suspended |

**Changed in version 6:** practice mode used to make nothing at all. Now the intranet login and the employee record are really made in the test database. Without
them nobody could try what the new joiner sees. Google and emails are still only pop-ups.

Every practice pop-up and page has a yellow **Practice** label, so nobody mistakes it for the real thing. **Fill test details** fills a page with invented answers.

### 2.2 How the production code is switched off

You asked for the production code to be written and commented out. I recommend, and use, **one switch** with the same effect. The code is complete and switched off:

| `ONBOARDING_MODE` | Where | Effect |
|---|---|---|
| `practice` | Always on staging and local | Pop-ups. The code that talks to Google, S3 and the email server is never reached |
| `off` | Production, until you say go | The feature is not visible at all |
| `live` | Production, with `ONBOARDING_LIVE=true` | The real thing. No pop-ups |

- **Why a switch and not comments:** commented-out code is not run by any test. It breaks unnoticed when something around it changes, and the first real person would be
  the test. Switched-off code is tested on every change, against an imitation of Google and S3.
- **Staging refuses to start** when somebody sets `ONBOARDING_LIVE=true` there. So staging can never make a real account by mistake.
- **Production refuses to start** in live mode when a key, the bucket or the Google unit is missing. So it is never half on.
- Practice mode cannot be turned on in production, because it shows the private link on the screen.

### 2.3 When you say "go for production"

| # | What | Who |
|---|---|---|
| 1 | Google setup of section 7.1, and the key of the service account | Google Workspace super administrator |
| 2 | S3 bucket and its two keys, section 13.2 | Whoever has the AWS account |
| 3 | HR, the accountant and a lawyer confirm the documents and the notice, section 12.6 | HR |
| 4 | Somebody who did not build it checks the form for security holes | You choose |
| 5 | Fill in the settings and set `ONBOARDING_LIVE=true` on the production server | Me or the server's owner |
| 6 | One invented person from start to end: real Google account, then delete it | HR and I together |
| 7 | First real person | HR |
| 8 | Optional: remove the pop-ups from the code. They cannot appear in production either way | Me |

## 3. Can the intranet create the Google account?

**Yes.** Google has an official interface for it, the [Directory API](https://developers.google.com/workspace/admin/directory/reference/rest/v1/users/insert).
HR would never open the Google Admin console: they press one button in the intranet, and our server asks Google to make the account.

### Does it always need a super administrator?

**No. A super administrator is needed once, to share the right.** After that there are two ways, and they can be used together:

| Way | What the super administrator does once | What trusted HR does |
|---|---|---|
| **A. Button in the intranet** (recommended) | Gives a technical account ("service account") a small Google role: read, create and update users | Presses **Start onboarding**. Needs **no Google admin rights** at all. A super admin of the *intranet* decides who has the button |
| **B. Google Admin console** | Gives one or two HR people Google's ready-made role [User Management Admin](https://support.google.com/a/answer/2405986?hl=en), limited to the unit "New joiners" | Creates and deletes accounts and resets passwords by hand in Google |

- Google limits way B by itself: this role works only for people who are **not administrators**, and cannot give anybody admin rights.
- **Use A for the daily work, and B for one or two trusted HR people** as a backup: a lost first password, or deleting the account of somebody who did not join.
- HR people with a Google admin role must use two-step sign-in.

What stays with Google's rules: every account needs a paid licence, and it
[can take up to 24 hours](https://support.google.com/a/answer/33310?hl=en) until all Google services work for a new person. Section 7 has the details.

## 4. What existed before, and what was missing

| Part | Today | Missing |
|---|---|---|
| Offer steps | `call_pending` → `called` → `offer_sent` → `accepted` → joined, or `did_not_join` | Nothing happens after `accepted` except a planned joining date |
| Candidate to employee | After **Mark joined**, HR can open "Add a person" with name, job title, joining date, phone and personal email filled in | A separate job that is easily forgotten. The rest is typed by hand |
| Link between the two | `employees.application_id`, one employee per application | Works. We keep it |
| Email and form after acceptance | None | Everything |
| Sign-in | Only with a company Google account that already exists in the intranet | The Google account is made by hand in the Admin console |
| Connection to Google | The interview calendar already writes to Google in the background and repeats after errors | A second connection, only for accounts |
| Employee documents | A table exists since the first migration, but no code uses it and it has no column for the file | Upload, encryption, checking, access rules |

**We can reuse:** the encrypted file storage of leave documents, the PDF/JPG/PNG checks, the email queue with the Pravi design, the editable automatic
emails, the form editor idea of the feedback forms, the to-do list, the request limits of the careers page, the audit trail, and the way the interview
calendar talks to Google.

## 5. Why our own form and not a real Google Form

**Decided: our own form.** The reasons, for later:

| Question | Real Google Form | Our own form in the same style |
|---|---|---|
| Can anyone fill it in? | **No.** With a file upload [they must sign in to a Google account](https://it.stonybrook.edu/help/kb/google-forms-with-file-upload-questions-and-shared-drives). Someone with only Outlook or Yahoo cannot | Yes, with a private link and a code |
| Where do PAN cards and bank details end up? | In the personal Drive of the form's owner; shared drives are not possible. If that person leaves or shares the folder, so do the files | Encrypted in our own S3 storage, every opening recorded |
| Filled in from the ATS | Only through a long link that contains the data | Yes |
| Ask again for one document | They open the whole form again, or HR writes an email | Yes, only that line |
| Can the system make the form? | No. [Google's interface cannot create upload questions](https://developers.google.com/workspace/forms/api/reference/rest/v1/forms), so HR builds it by hand | Yes |
| Getting the answers into the intranet | A connection that [has to be renewed every week](https://developers.google.com/workspace/forms/api/guides/push-notifications). It breaks when somebody changes a question | Already there |
| Deleting after "did not join" | By hand in Drive | By itself |
| HR can change questions | Yes | Yes, with our own editor |
| Work to build | Less for the form, more for the connection | More for the form, nothing to connect |

To the new person it works like a Google Form: one link, simple questions, an upload button, **Send**. HR can add, remove and reorder questions as in Google Forms.

## 6. The flow in detail

| # | When | Who | What they do | What the system does |
|---|---|---|---|---|
| 1 | Offer accepted | HR | **They accepted**, with a joining date if it is known | The candidate shows **Start onboarding** and **Did not join** |
| 2 | Same day or later | HR | **Start onboarding**, see the pop-up in section 10.1 | Checks that the company address is free |
| 3 | Within a minute | System | | Makes the Google account and an intranet login that opens only the forms |
| 4 | Directly after | System | | Emails the private address: company address, how to sign in, until when the forms are needed |
| 5 | Then | New joiner | Opens the sign-in page from the email, sees the first password once, signs in to Google and chooses their own | |
| 6 | Before the due date | New joiner | Signs in to the intranet, fills in the forms. Can stop and come back later | Shows only the forms. Saves every answer. Checks type and size of each file |
| 7 | When complete | New joiner | **Send** | Locks the forms, shows **Verification pending**, tells HR |
| 8 | Next | HR | Goes through it: every line **OK** or **Ask again** with a reason | Remembers who checked what and when |
| 9a | Something is wrong | HR | **Send back** | The open page of the new joiner changes by itself and asks only for these lines, with the reason. One email, for whoever closed the page. Back to step 7 |
| 9b | All is OK | HR | **Verify** | Makes the employee record with all answers, opens the intranet, tells the manager, sends a welcome email |
| 10 | Directly after | New joiner | | An open "Verification pending" page turns into the intranet by itself |
| 11 | First working day | System | Records a verified new joiner as joined, the next morning or at once when HR verifies on or after that day | Closes the application |

### Status of a new joiner

| Status | Meaning |
|---|---|
| **Creating account** | The Google account and login are being made |
| **Needs help** | Google refused, for example no free licence. HR sees why and what to do |
| **Forms sent** | They can sign in. Waiting for the forms |
| **To verify** | They pressed Send. HR has to check it, they see "Verification pending" |
| **Sent back** | Something has to be done again |
| **Verified** | Employee record made, the whole intranet is open |
| **Stopped** | They did not join, see section 12.3 |

In the ATS the candidate stays at `accepted` the whole time, until they count as joined, or HR presses Did not join.

## 7. The Google account

### 7.1 One-time setup by a Google Workspace super administrator

1. In Google Cloud, in the project of the intranet: turn on the **Admin SDK API** and create a **service account**, for example `intranet-accounts`.
2. In the Admin console, create an organisational unit **New joiners**, with the licence, apps and security rules new people should have.
3. Create a custom admin role **Intranet: new joiners** with only *Users → Read*, *Users → Create* and *Users → Update*. Update is needed to suspend somebody who
   does not join, and to give a new first password to somebody who never signed in.
4. [Assign this role to the service account](https://support.google.com/a/answer/9807615?hl=en). This way it does not need "domain-wide delegation", which would let it act as
   any employee.
5. Give new people time for two-step sign-in: set a
   [new user enrolment period](https://support.google.com/a/answer/9176657?hl=en), for example one week. Without it a new person can be locked out on their first day.
6. Put the key of the service account into the server's secrets, next to the ones that are there now.

**To test first:** Google describes each part of this, but we have not tried the combination. If a service account with this small role is not enough, we use the
way the interview calendar works today: a dedicated admin user, whose permission is stored once on the server.

### 7.2 What happens when HR presses Start onboarding

1. HR sees a suggested address: `first.last@praviresearch.com`. It is checked against the intranet, former employees included, and against Google.
2. The request is saved and a job picks it up within a minute. HR does not have to wait on the page.
3. The job creates the account with first name, last name, organisational unit and a random password that has to be changed at the first sign-in.
   It also writes our own reference into it.
4. If the connection breaks in the middle and the job repeats, Google answers "already exists". The job then compares the reference: if it is ours, it goes on; if not,
   it stops with **Needs help**. So nobody ever gets somebody else's account, and no account is made twice.
5. Only when Google has confirmed the account, the intranet login is made and the email is sent.

### 7.3 The first password

- Never in an email. The email has a button to the sign-in page.
- There they see the address and the password **once**. It is stored encrypted until then, deleted when shown, or after 14 days.
- Lost before the first sign-in? HR presses **Send the sign-in email again**, and there is a new one. After somebody has signed in, only Google or a Google administrator can
  help. The intranet then never touches the password.

### 7.4 Limits, so that this can never do damage

| Limit | Why |
|---|---|
| Google role only for reading, creating and updating ordinary users | A stolen key cannot delete anybody, read mail or touch administrators. **It could reset passwords**, so the key needs the same care as a password |
| Only for somebody HR started. There is no free "create Google user" page | No accounts without a new joiner behind them |
| Only `@praviresearch.com`, only the unit New joiners, never an administrator | |
| At most 10 accounts a day | Stops a mistake or misuse early |
| `onboarding.manage` **and** `people.manage` needed | HR and super admins, not everybody who sees candidates |
| Every attempt is in the audit trail, in Google's log too | |
| **Never on staging and local** | They practise only, see section 2 |

### 7.5 Without Google

HR can leave **Create a Google account** unticked and make the account in the Google Admin console. The intranet login and the forms work the same. After **Needs help**
there is the same choice. This way the feature can go live before the Google connection is ready.

## 8. What is filled in by itself

| Employee field | Comes from | Who can still change it |
|---|---|---|
| Name | Candidate | New joiner (as on the PAN card), then HR |
| Personal email, phone | Candidate | New joiner. HR confirms a different email address |
| Job title, department | Job | HR |
| Team | HR picks it. Teams of that department are shown first | HR |
| Manager | HR picks somebody, otherwise the team's manager | HR |
| Joined on | Joining date of the application | HR |
| Company email | Suggested from the name | HR |
| Role | `Employee` | HR. Only a super admin gives a created role or additional access |
| Date of birth, address, emergency contact and number | The form, required | New joiner, later under My profile |
| Blood group, wedding anniversary | The form, optional | Same |
| Résumé | The latest one of the application | Nobody. It is linked, not copied |

Pay from the screening call is **not** copied. It is what the candidate asked for, not what was agreed.

## 9. The form

### 9.1 Form templates

HR keeps any number of forms under **New joiners → Form templates** and adds the ones a person needs when onboarding starts. Every form can ask questions and for files.
Three exist from the beginning:

1. **Personal details:** name, date of birth (gives the age), phone, address, emergency contact, blood group, wedding anniversary, and any question HR adds.
2. **Documents:** see below.
3. **Previous employment:** the documents of experienced people. HR adds it for whom it is needed; the other two are chosen already.

Before sending there is the privacy notice and "Everything I entered is correct".

Each line has a text, a short help, the kind of answer and *required or optional*. Every answer goes to the employee page by itself: a question called Phone, Date of birth and
so on fills that field of the record, everything else is listed there under **Other details**. When two forms ask for the same field, the new joiner is asked once.
Templates can be copied and deleted. Changes apply to people who start from then on; forms that were already sent stay as they were. **A form that HR edits inside the
Start onboarding pop-up changes only for that person**, and a new form made there is only for them too, unless HR ticks "Save as a template too".
What no form asked for is empty in the employee record, and HR fills it in under People.
A super admin can give this access, `onboarding.manage`, to somebody else under Roles.

### 9.2 Documents, to be confirmed by HR and the accountant

| Document | Form | Required | Note |
|---|---|---|---|
| PAN card | Documents | Yes | For salary and tax |
| Photo ID and address proof | Documents | Yes | Passport, driving licence, voter ID, or masked Aadhaar. The person chooses |
| Passport-size photo | Documents | Yes | |
| Highest degree certificate or mark sheet | Documents | Yes | |
| Class 10 and class 12 mark sheets | Documents | No | |
| Cancelled cheque or bank passbook page | Documents | Yes | For salary |
| Signed offer letter | Documents | Yes | |
| Relieving or experience letter | Previous employment | Yes, can come later | Often only exists after the last working day |
| Last three salary slips | Previous employment | Yes | Several files on one line |
| PF number (UAN) and PF declaration | Previous employment | Yes | |
| Income and tax statement of the last employer | Previous employment | No | Form numbers changed in April 2026; ask the accountant |

**Files:** PDF, JPG or PNG, up to 5 MB each and 5 per line. Photos are made smaller in the browser first, because phone photos are often larger.
**I will have it later:** allowed where HR permits it, with a date. It does not stop the verification. They upload it later under **My profile → Documents**, and HR checks it.

## 10. Screens

### 10.1 Start onboarding (pop-up in the ATS and under New joiners)

```
┌ Start onboarding ────────────────────────────────────┐
│ Private email  [ ananya@mail.example ]               │
│ [x] Create a Google account                          │
│     Company email [ ananya.rao ] @praviresearch.com  │
│ Joining date   [ 18 Jan 2027 ]  Forms by [ 11 Jan ]  │
│ Team           [ Governance     v ]                  │
│ Reports to     [ Arjun Rao      v ]                  │
│ Role           [ Employee       v ]                  │
│ Forms          Personal details      [ Edit ] [ x ]  │
│                Documents             [ Edit ] [ x ]  │
│                [ + Add a form ]                      │
│                       Cancel   [ Start onboarding ]  │
└──────────────────────────────────────────────────────┘
```

The joining date may stay empty until the verification. The forms are due seven days before joining, or in seven days when there is no date.

### 10.2 What the new joiner sees

| When | Screen |
|---|---|
| Before the first sign-in | A small page behind the email: company address, first password once, two steps |
| Signed in, forms open | The forms HR added, and nothing else of the intranet |
| Forms sent | **Verification pending** |
| Sent back | Only the lines to do again, with HR's reason |
| Verified | The intranet, like every employee |

### 10.3 New joiners (page next to People)

People who accepted an offer stand at the top with **Start onboarding**. Below them everybody in progress, with joining date, how many answers are filled in, and status.
**Add a new joiner** is for somebody who was hired without the ATS.

### 10.4 Verify

Every answer has **OK** and **Ask again**, and documents open next to them. **Verify** works only when everything is OK, and asks for the joining date if it is still missing.
Company email, team, manager and role were chosen at the start and can be changed under **Change details**, except the company email.

### 10.5 Changes to existing screens

| Screen | Change |
|---|---|
| Candidate in the ATS | **Start onboarding** and **Did not join** after the acceptance, then **Onboarding** with the status after that. Joined is recorded by itself |
| ATS to-do | Start onboarding, account needs help, forms to verify, forms late, new document to check, promised document missing |
| Person page and My profile | New card **Documents**, with what is still open |
| Email templates, Roles | The new emails, the new access |

## 11. Emails

All use the Pravi design. Replies go to the HR person in charge. The wording can be changed under **ATS → Email templates** by HR, admins and super admins.
The first email cannot be switched off, because nobody could sign in without it.

| Email | To | When |
|---|---|---|
| Your company account is ready: how to sign in, forms by this date | Private address | The accounts were made |
| Please correct your forms | Private address | HR sends them back. One email for everything |
| Reminder | Private address | Three days before the due date, on the day, then every three days, five in total at most |
| Welcome to the intranet | Private address | Verified |

HR and the manager get a message in the intranet, not an email: forms received, an account needs help, somebody joins your team.

- Emails never contain a document, a password, a birth date, an address or HR's reason.
- Staging and local send none of them. A pop-up shows what would be sent.

## 12. Caveats, and how the plan deals with them

### 12.1 Google

| Caveat | What we do |
|---|---|
| **Every account costs money.** On a flexible plan each new account [raises the bill](https://support.google.com/a/answer/33310?hl=en); on an annual plan a licence must be free first | It is now paid from the **start of the onboarding**, also when joining is weeks away or they never come. Start later if that matters |
| No free licence | Status Needs help: "Buy a licence, then press Try again". No intranet login is made yet |
| Business editions end at 300 users | Same message. Far away for now |
| Gmail does not work at once; up to 24 hours | The email says so. Accounts are made before the first day, so there is time |
| Two-step sign-in locks out new people | Setup step 5 |
| They already made a private Google account with the company address | Google calls this a conflicting account. HR gets the message and a Google administrator solves it |
| The address was used by a former employee | Never suggested again. Old emails and the old intranet account belong to it |
| Two people with the same name, one-word names, letters such as é | Suggestion with a number (`ananya.rao2`), a single name, simple letters. HR can type another one |
| The name is wrong afterwards | Name in the intranet can be changed. The address is changed by a Google administrator and a super admin together, because sign-in depends on it |
| The key is stolen | Small role and daily limit, see 7.4. Change the key once a year and at once when in doubt |
| Google is down | The job repeats, like the interview calendar. After six times: Needs help |
| Google account made, intranet account fails | The job repeats only the second part. HR sees exactly which half exists |
| Deleting in Google | [Can be undone for 20 days](https://support.google.com/a/answer/1397578?hl=en). [A suspended account still costs money](https://knowledge.workspace.google.com/admin/billing/i-got-charged-for-too-many-users) |

### 12.2 Access before the first working day

| Caveat | What we do |
|---|---|
| **They have a company Google account before anybody has checked their documents.** They can send email as Pravi | A result of making the account first. Limit the unit "New joiners" in the Google Admin console, for example no shared drives and no mailing lists, and move people to the normal unit after the verification. **Decided:** the account is made first anyway |
| Before the verification they could look around the intranet | They cannot. The server refuses everything except their own forms, not only the screen |
| After the verification they see names, teams, birthdays and holidays before they are colleagues | Accepted with this decision. HR can verify later |
| They appear in lists and team trees | Only from their joining date on |
| Leave is credited before they joined | Only from the joining date on |
| They ask for leave before they joined | Refused for days before the joining date |

### 12.3 They do not join after all

HR presses **Did not join**, at any time after the acceptance.

| What | What happens |
|---|---|
| Intranet login | Closes at once |
| Google account | Suspended by the job within minutes. Not deleted, so a mistake can be undone. **A suspended account still costs money**, so a Google administrator deletes it later |
| Google account that HR made by hand | HR closes it in the Admin console |
| Links and reminders | Stop |
| Documents and answers | Deleted after 30 days |
| Employee record, if there was already one | Stays, closed, because records are never deleted |

### 12.4 The form

| Caveat | What we do |
|---|---|
| Most people open the email on a phone, but our rule is "desktop only" | Exception for the sign-in page and the forms only, see decision 5 |
| The link is forwarded or the mailbox is shared | **Decided: no extra code.** Whoever opens the link first can see the first password, once. If it was already shown when the new joiner comes, HR sends the email again: a new link and password, and the old ones stop. The forms need the company account |
| Wrong address, or the mail is in spam | HR sees when an address was refused, corrects it and sends again. The old link stops working. HR also has the phone number |
| Salary slips and tax PDFs with a password | Refused with a clear text: "Save it without a password and upload it again" |
| Blurred or wrong document | Ask again, with a reason |
| Two of HR work on it at once | The second one gets "Somebody already checked this" |
| They never answer | Reminders, and a line in HR's to-do from the first day they are late |
| A document is fake | HR checks by eye only. The system cannot tell. See background check in section 17 |
| HR verifies by mistake | The button asks once more. After that see section 12.3 |
| Offer marked as accepted by mistake | Nothing is sent or made until HR presses Start onboarding. A real **Undo** back to "Offer rolled out" is not built |

### 12.5 People who are not simply new

| Case | What happens |
|---|---|
| Already works here, got another job inside | Found by the private email address. The pop-up says "works here already": change the record under People |
| Worked here before and comes back | Found by the personal email. Today an account cannot be opened again and a record has only one joining date, so this is a later addition. Until then the page says so |
| Accepted two of our offers | One open onboarding per person. The second one is refused with a message |
| Hired without the ATS | **Add a new joiner** under New joiners, then the same steps |
| Accepted before this feature exists | They show **Start onboarding** like everybody else |
| Intern or contractor who needs no Gmail | Not possible: the forms and the intranet need a company Google account. Use Add a person |
| HR person in charge leaves | To-dos and messages go to all of HR, or to the super admins when there is no HR. Whoever works on it first is in charge from then on |

### 12.6 Law and keeping data

This is not legal advice. **HR, the accountant and a lawyer have to confirm this part before real people use it.**

| Topic | What we found | What we do |
|---|---|---|
| Aadhaar | We found no official source that settles whether a private employer may keep a copy. [A government notice reported in the press](https://www.dtnext.in/amp/story/news/national/share-masked-version-not-photocopy-govt-advisory-on-aadhaar) advised sharing only the masked version, which shows the last four digits. As far as we know that notice was withdrawn later | Never required, and only the masked version. **Ask the lawyer whether to leave Aadhaar out completely** |
| Appointment letter | The labour codes apply since 21 November 2025 and [the ministry lists a mandatory appointment letter](https://pib.gov.in/PressReleasePage.aspx?PRID=2192463) | Later addition, see section 17. By hand until then |
| Data protection (DPDP Act) | The [main duties start in May 2027](https://www.taxmann.com/post/blog/analysis-indias-dpdp-act-and-rules/) | A notice on the form says what we collect, why and how long. Version and time are stored |
| Tax and PF forms | The Income-tax Act 2025 [changed form numbers](https://www.businesstoday.in/personal-finance/tax/story/new-income-tax-act-2025-explained-12-key-tax-forms-changing-from-april-1-2026-530661-2026-05-10); there is a [new EPF scheme](https://www.zoho.com/in/payroll/academy/taxes-and-compliance/epf-scheme-2026-guide.html) | No form number is in the code. HR writes the list |
| Keeping documents | No fixed period found that covers all of them | Did not join: 30 days. Left the company: a period HR and the lawyer set. Replaced and refused files: the next night |

Deleted files are gone from S3 for good after seven more days, see section 13.2. Deleted answers can stay in old database copies until those expire.

## 13. Security and storage

### 13.1 The private link

It opens only the sign-in page with the company address and the first password, never the forms.

- Its key is made while the email is sent and is never stored, like the Approve button in leave emails. It stands after a `#` in the address, so it never reaches server logs.
- It is enough by itself, without a code. That is why the password is shown only once and only after a click.
- The link stops after 14 days, when the email is sent again or the private address is changed, and at once when they do not join.

### 13.2 Documents in S3

```
 Browser  --HTTPS-->  Our server                                  -->  S3, Mumbai
                      checks type, size, password                      private, encrypted a second time
                      encrypts the file with our own key
                      gives it a random name
                           |
                           v
                      Database: file name, S3 name, checksum, state, encrypted answers
```

| Topic | Plan |
|---|---|
| Bucket | A new, separate one in Mumbai (`ap-south-1`), where the server already is. All public access blocked, only HTTPS. Not the bucket of the backups |
| Encryption | Twice: our server encrypts every file **before** it leaves, with the keys used for personal data today, and S3 encrypts it again. Somebody who gets into S3 alone sees nothing readable |
| Names | Random, such as `onboarding/7f3a…`. No person or document type can be seen in S3 |
| The way in and out | Always through our server. The browser never gets an S3 address, so there is no link that could be passed on, and every opening is checked and recorded |
| Who can reach S3 | Two own technical keys, usable only from our server's address. The website may save and read; only the nightly job may delete and list. Neither can reach the backups |
| Why not the server's own AWS rights | They include the backups, and the server keeps them away from the programs on purpose. That stays so |
| Deleting | The job deletes the file. S3 keeps the old version for 7 days against mistakes, then it is gone for good |
| Something fails halfway | The file is saved in S3 first, then in the database. A nightly job removes files that no record knows |
| S3 does not answer | The upload says "Please try again". Nothing else is affected |
| Backups | Files are no longer part of the nightly database copy. S3 stores them in several data centres. **The encryption keys must be kept separately, as today: without them the files are lost** |
| Staging and local | No bucket. In practice mode the encrypted files are in the test database, with invented documents only |
| Viruses | Only real PDF, JPG and PNG files, checked by content and shown in a closed frame that cannot run anything. A virus scanner is a later addition: it has to run on our server before the encryption, and the staging server is too small for it |

**The typed answers stay in the database, encrypted.** The employee record, birthdays and leave work with them, and S3 is made for files.
Résumés and leave documents stay where they are for now. They can move to S3 later in the same way.

### 13.3 More protection for the form

| Risk | Protection |
|---|---|
| Somebody guesses links | Long random key, and a limit of tries per minute |
| Other websites send something in the person's name | The same protection as the rest of the intranet |
| A file pretends to be a PDF | Checked by content, not by name. 5 MB each, 60 uploads per person at most |
| Someone reads along | HTTPS only. The page is never stored by the browser and never in search engines |
| Shared or public computer | After sending, the forms show no answers any more |
| HR looks at more than needed | Every opening is recorded with name and time |
| The key for S3 or Google is stolen | Small rights, only from our server, changed once a year and at once when in doubt |

Before real people use it, somebody who did not build it should check the form for security holes.

### 13.4 Who may see what

| | New joiner | HR | Super admin | Admin | Manager |
|---|---|---|---|---|---|
| Name, job title, joining date | Own | Yes | Yes | Yes | Of their own team |
| Answers and documents | Own answers, file names | Yes | Yes | **No** | No |
| Start onboarding, verify | No | Yes | Yes | No | No |
| Change the form | No | Yes | Yes | No | No |

One new access, **`onboarding.manage`**, for HR and super admins. It is separate because admins have `people.manage` too, and do not need to see PAN cards and
bank details. A super admin can give it to somebody else under Roles.

The database rows have row-level security from the first day, and each file has a checksum.

## 14. What changes in the code

### 14.1 Database: migrations `0038_onboarding` and `0040_onboarding_form_templates`

| Table | Change |
|---|---|
| `onboarding_forms` | **New.** The form templates: name, whether it is chosen already, active |
| `onboarding_questions` | **New.** The questions and files of each template: text, help, kind, required, may come later, order, active, and which employee field it fills |
| `onboardings` | **New.** One per person: application (may be empty), status, HR in charge, contact email (encrypted), planned company email, role, team, manager, due date, link number, accepted notice, Google ID, first password (encrypted, deleted when shown), state and tries of both accounts, fixed error code |
| `onboarding_answers` | **New.** One line per question and person: the name of the form and the question as they were, answer (encrypted), state, reason, promised day, who checked it and when |
| `onboarding_files` | **New.** One line per file: its random name in S3, file name, type, size and checksum. The old, unused table `employee_documents` stays as it is |
| `users` | `onboarding_id` and `is_joining`: this login opens only the forms |
| `stored_files` | **New.** Takes the place of S3 in practice mode. Always empty in production |
| `permissions`, `grants.sql` | `onboarding.manage` and its default roles, row-level rules, delete rights only for the jobs role |

The joining date stays only in `applications.joining_on` until the employee record exists. For people without an application it is kept in the onboarding.

### 14.2 Backend: a new part, `apps/onboarding`

All addresses are described in [ONBOARDING_API.md](ONBOARDING_API.md).

| File | Change |
|---|---|
| `onboarding/integrations/google_directory.py` | **New.** Look up, create and suspend a user, set a first password. Uses the `google-auth` library we already have and the error handling of the calendar |
| `onboarding/integrations/storage.py` | **New.** Save, read and delete a file: S3 in live mode, the test database in practice mode. New library: `boto3` |
| `onboarding/management/commands/create_accounts.py` | **New job, every minute.** One person at a time, outside a database transaction, safe to repeat |
| `onboarding/management/commands/remind_onboarding.py`, `clean_onboarding.py` | **New jobs, daily** |
| `deployment/server/jobs.py`, `config/settings/` | The jobs; the switch `ONBOARDING_LIVE`, which staging refuses; `GOOGLE_WORKSPACE_*` and `DOCUMENTS_*` settings, which live mode needs |
| `deployment/aws/` | A description of the production bucket, its rules, and the two technical keys. Staging gets nothing |
| `recruitment/services/offers.py` | Did not join stops the onboarding |
| `common/authentication.py` | A login of a new joiner opens only their own forms |
| `people/services/employees.py` | "Joined first" becomes "verified by HR" |
| `people/queries/employees.py`, `hrms/queries/employees.py`, `hrms/services/accrual.py`, `requests.py` | People count from their joining date on: lists, trees, credit, requests |
| `recruitment/services/automatic_emails.py`, `todo.py`, `queries/retention.py`, `middleware.py` | New emails, to-do lines, deletion, upload limits |
| `docs/` | `PEOPLE_API.md`, `HIRING_STEPS_API.md`, `MESSAGES.md`, `DATA_PROTECTION.md`, `GOOGLE_AUTH.md`, new `ONBOARDING_API.md` |

### 14.3 Frontend

| Part | Change |
|---|---|
| `features/recruitment/dialogs/offer-dialogs.tsx`, `use-actions.tsx`, `candidate-panel.tsx`, `todo-text.ts` | Start onboarding and Did not join after the acceptance |
| `features/onboarding/`, `app/people/joiners/`, `shared/lib/navigation.ts` | **New.** List, verify page, form templates, menu entry |
| `app/welcome/` | **New** sign-in page for the first day, outside the login |
| `features/onboarding/own/`, `shell/layout/app-shell.tsx` | **New.** Forms and "Verification pending" instead of the intranet |
| `features/settings/my-profile-page.tsx`, `features/people/person-page.tsx` | Documents card |

## 15. Order of work

Each step works on its own and gets its own pull requests, backend and frontend.

| Step | What it gives | State |
|---|---|---|
| **0. Google**, by your Workspace administrator | Section 7.1. Only needed for production | Waiting |
| **1. Start** | Two buttons after the acceptance, pop-up, Google account, login for the forms only, email, sign-in page | **Built** |
| **2. Forms** | Form templates that HR edits and adds to each person, "Verification pending" | **Built** |
| **3. Verify** | Check, send back, employee record, the intranet opens, did not join | **Built** |
| **4. Nobody forgets** | Reminders, deleting old documents, to-do lines for HR, Documents under My profile and on the person page, editable emails, handing over when HR in charge leaves | **Built** |
| **5. Additions** | See section 17 | Chosen after step 4 |

"Built" means: works in practice mode, and the live part is tested against an imitation of Google and S3. Real people use it only after the checklist in section 2.3.

### How we know it works

- Accepted → start → sign-in → all forms → pending → sent back → sent again → verified → intranet opens, once from start to end in the browser.
- Before the verification the login of a new joiner is refused everywhere except at their own forms.
- The employee record has every field of section 8 and the documents, without HR typing them again.
- Google is replaced by a fake in the tests: success, address taken, our own account found again, no licence, no permission, no answer, and a break between the two accounts. Never two
  accounts, and never an intranet login without a Google account, unless HR makes that one by hand.
- The password is never in an email, a log, the audit trail or the queue, and is shown once.
- A file in S3 cannot be read without our key, the bucket refuses everybody else, and a deleted record leaves no file behind.
- A used, old, changed or foreign link opens nothing. One new joiner can never reach another one's form.
- An admin and a manager get "not allowed" for answers and documents, tested with the real database roles.
- Somebody with a later joining date is in no list, gets no leave and cannot ask for any before it.
- In practice mode no email is sent, and nothing connects to Google or S3.
- Staging refuses to start in live mode; production refuses to start in live mode with a setting missing.
- All existing tests still pass, and the migration works forwards and backwards.

## 16. Decisions needed

| # | Question | My recommendation |
|---|---|---|
| 1 | Real Google Form, or our own? | **Decided: our own** |
| 2 | Who can do the one-time Google setup of section 7.1, and which HR people are trusted with the button and with way B? | Names are needed before production. One or two people for way B |
| 3 | When are the accounts made? | **Decided: when HR starts the onboarding.** The whole intranet opens after the verification |
| 4 | Is a second person needed before accounts are made? | No. HR alone, with the limits of section 7.4 |
| 5 | Shall the form work on phones? | Yes, only the form |
| 6 | Which questions and documents are required? | Section 9, checked by HR and the accountant |
| 7 | Can accounts be made while a document is still missing? | Only for lines marked "may come later", such as the relieving letter |
| 8 | How are company addresses written? | `first.last@praviresearch.com`, with a number when it is taken |
| 9 | Which Google plan do you have, and how many licences are free? | Check it in the Admin console under Billing |
| 10 | How long do we keep documents of people who did not join? | 30 days |
| 11 | Who has access to the AWS account and can add the bucket? | A name is needed before production |
| 12 | Where are accounts really made? | **Decided: only in production, after you say go.** Section 2 |
| 13 | Shall HR also delete Google accounts from the intranet? | Open. Did not join suspends the account. I would leave deleting to a Google administrator |
| 14 | Google account before the verification? | **Decided: yes**, as soon as HR starts the onboarding. Limits for the unit "New joiners" are optional, see section 12.2 |

## 17. Additional functions

Not part of steps 0 to 4. Size is relative: small fits into an existing screen, large is a project of its own.

### Most useful first

| Function | What it does | Size |
|---|---|---|
| Answer the offer online | **Accept** and **Decline** buttons in the offer email. Accepting opens the form by itself | Medium |
| Leaving the company | The same idea backwards: HR sets the last day, the intranet account closes on it, tasks for equipment and the Google account | Medium |
| Offer and appointment letter as PDF | From a template with name, job title, pay, joining date and letterhead. Needs the agreed pay as a new, protected field | Medium |
| Employee number | Given at the verification, such as `PR-0042`. There is none today | Small |
| Checklist for the first day | Laptop, ID card, seat, introduction: tasks with a person and a day | Medium |
| Google groups by team | A new person gets the mailing lists and shared drives of their team. Needs one more Google permission | Medium |
| Probation | End date, reminder to the manager, then confirm or extend | Medium |

### More with Google and S3

| Function | What it does | Size |
|---|---|---|
| Suspend from the intranet | Closing the account of any employee also suspends it in Google. Today this happens only for people who did not join | Medium |
| Keep names equal | A new job title, team or manager in the intranet also shows in the Google directory. Uses the same Google role | Medium |
| Licence counter | HR sees how many licences are free before they verify | Small |
| First-day calendar | Invitations for the welcome meeting with HR and the manager, through the existing calendar connection | Small |
| Compare once a week | Lists people who exist in Google but not in the intranet, and the other way round | Small |
| Virus scanner | Every file is scanned before it is stored. Needs a bigger server | Medium |
| Résumés and leave documents to S3 | Same storage as the onboarding documents; the database and its copies get smaller | Medium |
| Slack invitation | HR's task by itself, if the Slack plan allows it | Medium |

### Later

| Function | What it does | Size |
|---|---|---|
| Policies to accept | Leave policy, confidentiality, code of conduct, with version and time | Small |
| Sign letters online | Through a provider that is valid in India. Costs per signature | Large |
| Background check | Status and result per person, with their consent | Medium |
| Check of PAN and bank account | Through a paid service: does the number belong to this name? | Medium |
| DigiLocker | People share official documents instead of uploading photos. Needs an approval as partner | Large |
| Returning employees | Open an old account again, with more than one period of employment | Large |
| Different forms | For interns, contractors or a department | Small |
| Pay and bank details as fields | Encrypted, only for `pay.view`, ready for payroll | Large |
| Download for the accountant | One ZIP or Excel file per person or month. Every download is recorded | Small |
| Documents that expire | Reminder before a passport or visa ends | Small |
| Welcome on the dashboard | Colleagues see who joined this week | Small |
| Buddy and questions after 7, 30 and 90 days | A colleague for the start, and short questions for HR | Medium |
| Numbers for HR | Days from offer to joining, accepted but did not join, forms late | Small |

**My order after step 4:** answer the offer online, leaving the company, employee number, then the letters. Leaving comes early because every account the intranet makes
also has to be closed one day.
