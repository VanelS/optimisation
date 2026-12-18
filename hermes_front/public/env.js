// Runtime configuration (replaced per environment from env.template.js).
// mock: false (default) calls the back end at apiUrl; set it to true to serve fixture data from the front itself.
window.env = {
  apiUrl: 'http://localhost:8000/api',
  mock: false,
  secret: 'hermes',
  ADMIN: 'NXIH1-ASHTAG_FINSAIGHT_HERMES_ADMIN',
  USER: 'NXIH1-ASHTAG_FINSAIGHT_HERMES_USER',
  USER_MANAGER: 'NXIH1-ASHTAG_FINSAIGHT_HERMES_USER_MANAGER',
};
