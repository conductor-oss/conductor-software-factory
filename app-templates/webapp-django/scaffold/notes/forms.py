from django import forms

from notes.domain import InvalidNote, clean_title
from notes.models import Note


class NoteForm(forms.ModelForm):
    class Meta:
        model = Note
        fields = ["title", "body"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "ui-input", "autocomplete": "off"}),
            "body": forms.Textarea(attrs={"class": "ui-textarea", "rows": 4}),
        }

    def clean_title(self) -> str:
        try:
            return clean_title(self.cleaned_data.get("title") or "")
        except InvalidNote as e:
            raise forms.ValidationError(str(e)) from e
