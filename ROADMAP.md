# Roadmap

Ideas, not promises.

- **Plex**: read what is on your own Plex server and count it like a
  streaming service you have.
- **Login without a provider of your own**, with passwords kept here, if
  someone needs it. Today it takes an OpenID Connect provider.
- **More languages** when someone asks; see the README for how to add one.
- **iOS app** for your own server, where the family keeps one shelf
  together; in testing. Without a server it shows a sample shelf to look
  around. The server has what it needs so far: `/api/notices` for the app's
  notifications, `api` in the state, the login with a token per device, and the
  VPN way in the README.
- **Changes made away from home**: the iOS app keeps a copy of the shelf,
  collects changes while it cannot reach the server and sends them once it can.
  The server then has to recognize a change it already has, so no evening is
  logged twice, and go by when a change was made, not when it arrived.
- **Connected devices and their sync status** in the settings: last sync,
  changes taken and refused. Today the device list needs a login and only shows
  when a device was last used.
