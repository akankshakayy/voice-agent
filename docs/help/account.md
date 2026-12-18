# Your account

URL: /account
Who can open it: admin, ops, rm, pending (every signed-in account; it is the only page an account with no access
can reach, besides its "pending" page)

## What it is for

Your own account settings: see your name, email, access level and RM profile; change your password or email; and
see where and when your account was signed in, with a button to sign out on every device. Everything here applies
only to your own account. To get the account settings, click your name at the top right of any page.

## Sections

### Your account
- **Name**, **Email** with "confirmed" or "not confirmed", **Access** (your role), **RM profile** (or "none").
- **Send link again** (only if your email is not confirmed and email is set up on the server): sends a new
  confirmation link to your email.

### Change password
- **Current password**, **New password** (the hint shows the minimum length), **Type it again**, then
  **Change password**.
- Messages: "Use at least N characters", "The two new passwords don't match", "Password changed.", or the server's
  reason (for example a wrong current password).
- Your other devices are signed out when the password changes.

### Change email
- **New email**, **Your password**, then **Send confirmation link**.
- The email changes only after you open the link sent to the new address. If it is the email the RM calling sheet
  has for you, your RM profile is linked too.
- If email is not set up on the server, the button is disabled with: "Email isn't set up on this server yet; an
  admin can change it for you."

### Sign-in activity
- "signed in on N devices", then a list of events with time and IP address: Signed in, Wrong password, Blocked
  after too many tries, Account created, Password changed, Wrong current password, Password reset by link, Reset
  link asked for, Admin made a reset link, Email confirmed, Email change asked for, Email changed, Linked to RM
  profile, Access changed, Signed out everywhere.
- **Sign out everywhere**: asks "Sign out on every device, including this one?" then signs you out everywhere and
  takes you to the sign-in page.

## How to ...

### Change your password
1. Type your **Current password**.
2. Type the **New password** twice (at least the minimum length shown).
3. Click **Change password**. Other devices are signed out.

### Change your email
1. Type the **New email** and **Your password**.
2. Click **Send confirmation link**.
3. Open the link in the new mailbox. Until then your old email stays.

### Sign out of a lost phone or shared computer
1. Click **Sign out everywhere** and confirm.
2. If you see activity you don't recognise, change your password and tell your admin.

### Get access to more pages
1. The **Access** line shows your role. Only an admin can change it, on the Users page (/users).

## Filters and links
- The page has no filters and reads no URL parameters.

## Good to know
- Nobody else's account can be changed here; admins manage other accounts on the Users page.
- Your password is never shown. If you forgot it, use "Forgot password?" on the sign-in page, or ask an admin for a
  one-time reset link.
- An account with no access ("pending") can open this page but no other page until an admin gives it a role.
