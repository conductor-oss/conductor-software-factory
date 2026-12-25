import 'package:shared_preferences/shared_preferences.dart';

class PocketJournal {
  final _storage = SharedPreferencesAsync();
  static const _entriesPreference = 'pocket-journal.entries.v1';

  Future<List<String>> read() async => await _storage.getStringList(_entriesPreference) ?? [];
  Future<void> save(List<String> entries) =>
      _storage.setStringList(_entriesPreference, entries);
}
