import 'package:flutter/foundation.dart';

import '../../data/pocket_journal.dart';

class HomeModel extends ChangeNotifier {
  HomeModel(this.journal);
  final PocketJournal journal;
  List<String> entries = [];
  bool ready = false;
  bool failed = false;

  Future<void> load() async {
    try {
      entries = await journal.read();
      failed = false;
      ready = true;
    } catch (_) {
      failed = true;
    }
    notifyListeners();
  }

  Future<void> add(String entry) async {
    final updated = [entry, ...entries];
    await journal.save(updated);
    entries = updated;
    notifyListeners();
  }
}
