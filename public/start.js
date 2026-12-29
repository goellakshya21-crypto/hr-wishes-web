'use strict';
/* Runs last, when every page is ready. */
(async () => {
  if (!url || !key) return view('setup');
  S.login = readLogin();
  if (!S.login) return showLogin();
  $('email').value = S.login.email;
  try { await enter(); await backFromMicrosoft(); } catch (e) { if (!e.loggedOut) showLogin(e.message); }
})();
