import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import 'features/home/home_model.dart';
import 'data/pocket_journal.dart';
import 'features/home/home_screen.dart';
import 'theme/tokens.dart';

void main() {
  runApp(const App());
}

class App extends StatelessWidget {
  const App({super.key});

  @override
  Widget build(BuildContext context) {
    return ChangeNotifierProvider(
      create: (_) => HomeModel(PocketJournal())..load(),
      child: MaterialApp(
        title: 'Pocket Journal',
        theme: uxTheme(Brightness.light),
        darkTheme: uxTheme(Brightness.dark),
        home: const HomeScreen(),
      ),
    );
  }
}
