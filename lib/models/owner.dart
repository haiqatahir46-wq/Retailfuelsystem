/// The signed-in station owner, as the drawer and Profile show them.
class Owner {
  final String name;

  /// '' when the owner signed up with a username rather than an email.
  final String email;

  /// The day the account was made, as the server recorded it; null when
  /// not known (the demo data), and Profile then leaves that figure out.
  final DateTime? since;

  const Owner({required this.name, required this.email, this.since});

  /// The owner implied by the signup form's "Username or Gmail" field: text
  /// containing '@' is the email and the part before the '@' is the name;
  /// anything else is the name, with no email. A name that comes out blank
  /// falls back to 'Owner' so the drawer and Profile never show an empty
  /// heading.
  factory Owner.fromSignup(String usernameOrEmail) {
    final typed = usernameOrEmail.trim();
    final at = typed.indexOf('@');
    final name = (at >= 0 ? typed.substring(0, at) : typed).trim();
    return Owner(name: name.isEmpty ? 'Owner' : name, email: at >= 0 ? typed : '');
  }
}

/// How long an account made on [since] has existed by [now], for Profile:
/// whole years once it's a year old ("2 Years"), else whole months ("5
/// Months"), else days ("12 Days"). Only the dates count, not the time of
/// day, and a [since] after [now] (a clock that's behind) reads 0 Days.
({int value, String unit}) accountAge(DateTime since, DateTime now) {
  final start = DateTime(since.year, since.month, since.day);
  final today = DateTime(now.year, now.month, now.day);
  var months = (today.year - start.year) * 12 + today.month - start.month;
  if (today.day < start.day) months--;
  if (months >= 12) {
    final years = months ~/ 12;
    return (value: years, unit: years == 1 ? 'Year' : 'Years');
  }
  if (months >= 1) return (value: months, unit: months == 1 ? 'Month' : 'Months');
  final days = today.difference(start).inDays.clamp(0, 31);
  return (value: days, unit: days == 1 ? 'Day' : 'Days');
}
