import 'package:app/data/pocket_journal.dart';
import 'package:app/features/home/home_model.dart';
import 'package:app/features/home/home_screen.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

class MemoryJournal implements PocketJournal {
  List<String> entries = [];
  @override
  Future<List<String>> read() async => entries;
  @override
  Future<void> save(List<String> updated) async {
    entries = updated;
  }
}

void main() {
  testWidgets('an observation can be written and opened from the journal', (
    tester,
  ) async {
    final journal = MemoryJournal();
    await tester.pumpWidget(
      ChangeNotifierProvider(
        create: (_) => HomeModel(journal)..load(),
        child: const MaterialApp(home: HomeScreen()),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.text('Add observation'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'Swallows over the bridge');
    await tester.tap(find.text('Save observation'));
    await tester.pumpAndSettle();
    expect(await journal.read(), ['Swallows over the bridge']);
    await tester.tap(find.text('Swallows over the bridge'));
    await tester.pumpAndSettle();
    expect(
      find.descendant(
        of: find.byType(SelectionArea),
        matching: find.text('Swallows over the bridge'),
      ),
      findsOneWidget,
    );
  });
}
