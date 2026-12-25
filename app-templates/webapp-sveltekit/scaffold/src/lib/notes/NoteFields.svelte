<!-- The create form's fields, its error summary and its submit button. The page owns the <form method="POST">,
     so the form works before JavaScript loads; with JavaScript, {@attach enhance()} submits it in place and `submitting`
     shows the pending state. The browser's checks are a convenience: the form action validates every submission. -->
<script lang="ts">
  import { BODY_MAX, TITLE_MAX, type FieldErrors } from "#lib/domain/notes";
  import { Button, TextArea, TextField } from "#lib/ui";

  type Props = { errors?: FieldErrors; values?: { title: string; body: string }; submitting?: boolean };
  let { errors = {}, values, submitting = false }: Props = $props();
  const failed = $derived(Object.keys(errors).length > 0);
</script>

{#if failed}
  <p role="alert" class="ui-field__error">Check the fields marked below.</p>
{/if}
<TextField label="Title" name="title" required maxlength={TITLE_MAX} value={values?.title ?? ""} error={errors.title}
  autocomplete="off" />
<TextArea label="Note" name="body" rows={8} maxlength={BODY_MAX} value={values?.body ?? ""} error={errors.body}
  hint="Optional, up to {BODY_MAX.toLocaleString('en')} characters." />
<div class="ui-row">
  <Button type="submit" variant="primary" loading={submitting} disabled={submitting}>Save note</Button>
</div>
