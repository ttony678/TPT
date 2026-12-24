// Whose data this is (Tony Dec 23 2026: the Space and the
// hosted chart both survive; every user-data row carries
// user_id). The Space is Tony's alone, so his id is hardcoded
// here. The hosted app has no such constant: it reads the
// Authelia Remote-User header per request. Same value as his
// Authelia username.
export const SPACE_USER_ID = "tony";
