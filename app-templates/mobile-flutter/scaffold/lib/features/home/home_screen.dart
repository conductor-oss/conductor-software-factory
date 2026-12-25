import 'package:material_ui/material_ui.dart';
import 'package:provider/provider.dart';

import '../../theme/tokens.dart';
import 'home_model.dart';

class HomeScreen extends StatelessWidget {
  const HomeScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final model = context.watch<HomeModel>();
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Pocket Journal')),
      body: SafeArea(
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 600),
            child: ListView(
              padding: const EdgeInsets.fromLTRB(
                UxTokens.space4,
                UxTokens.space4,
                UxTokens.space4,
                100,
              ),
              children: [
                Card(
                  color: theme.colorScheme.primaryContainer,
                  child: Padding(
                    padding: const EdgeInsets.all(UxTokens.space6),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Icon(
                          Icons.explore_outlined,
                          size: UxTokens.space8,
                          color: theme.colorScheme.onPrimaryContainer,
                        ),
                        const SizedBox(height: UxTokens.space4),
                        Text(
                          'FIELD PROMPT  /  01',
                          style: theme.textTheme.labelMedium?.copyWith(
                            color: theme.colorScheme.onPrimaryContainer,
                          ),
                        ),
                        Text(
                          'What caught your eye?',
                          style: theme.textTheme.headlineMedium?.copyWith(
                            color: theme.colorScheme.onPrimaryContainer,
                          ),
                        ),
                        const SizedBox(height: UxTokens.space2),
                        Text(
                          'A sound, a shape, a small change. Keep one detail from today.',
                          style: TextStyle(
                            color: theme.colorScheme.onPrimaryContainer,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: UxTokens.space6),
                Text('Your observations', style: theme.textTheme.titleLarge),
                const SizedBox(height: UxTokens.space2),
                if (model.failed)
                  TextButton(
                    onPressed: model.load,
                    child: const Text('Could not open journal. Retry'),
                  )
                else if (!model.ready)
                  const LinearProgressIndicator()
                else if (model.entries.isEmpty)
                  const Text(
                    'Nothing recorded yet. Add an observation to start your journal.',
                  )
                else
                  for (final entry in model.entries)
                    Card(
                      child: ListTile(
                        leading: const Icon(Icons.bookmark_outline),
                        trailing: const Icon(Icons.chevron_right),
                        title: Text(
                          entry,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                        ),
                        onTap: () => Navigator.push(
                          context,
                          MaterialPageRoute<void>(
                            builder: (_) => Scaffold(
                              appBar: AppBar(title: const Text('Observation')),
                              body: SafeArea(
                                child: ListView(
                                  padding: const EdgeInsets.all(
                                    UxTokens.space6,
                                  ),
                                  children: [
                                    SelectionArea(
                                      child: Text(
                                        entry,
                                        style: theme.textTheme.titleLarge,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
              ],
            ),
          ),
        ),
      ),
      floatingActionButton: !model.ready
          ? null
          : FloatingActionButton.extended(
              icon: const Icon(Icons.edit_outlined),
              label: const Text('Add observation'),
              onPressed: () => Navigator.push(
                context,
                MaterialPageRoute<void>(builder: (_) => _Compose(model: model)),
              ),
            ),
    );
  }
}

class _Compose extends StatefulWidget {
  const _Compose({required this.model});
  final HomeModel model;
  @override
  State<_Compose> createState() => _ComposeState();
}

class _ComposeState extends State<_Compose> {
  final text = TextEditingController();
  bool saving = false;
  String? error;

  @override
  void dispose() {
    text.dispose();
    super.dispose();
  }

  Future<void> save() async {
    final entry = text.text.trim();
    if (entry.isEmpty) {
      setState(() => error = 'Write an observation first.');
      return;
    }
    setState(() {
      saving = true;
      error = null;
    });
    try {
      await widget.model.add(entry);
      if (mounted) Navigator.pop(context);
    } catch (_) {
      if (mounted) {
        setState(() {
          saving = false;
          error = 'Could not save. Your draft is still here.';
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('New observation')),
    body: SafeArea(
      child: ListView(
        padding: const EdgeInsets.all(UxTokens.space5),
        children: [
          TextField(
            controller: text,
            autofocus: true,
            minLines: 3,
            maxLines: 8,
            maxLength: 2000,
            decoration: InputDecoration(
              labelText: 'What did you notice?',
              errorText: error,
            ),
          ),
          FilledButton(
            onPressed: saving ? null : save,
            child: const Text('Save observation'),
          ),
        ],
      ),
    ),
  );
}
