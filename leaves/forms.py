from django import forms
from django.contrib.auth import get_user_model

from ta.models import TAAssignment

from .models import LeaveCategory

User = get_user_model()


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"accept": ".pdf,.jpg,.jpeg,.png"}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single = super().clean
        if isinstance(data, (list, tuple)):
            return [single(d, initial) for d in data if d]
        return [single(data, initial)] if data else []


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, attrs=None, format="%Y-%m-%d"):
        super().__init__(attrs=attrs, format=format)


class LeaveApplicationForm(forms.Form):
    """Parses user input. Business rules (eligibility, balance, TA checks) live in
    leaves.services.workflow.validate_request so they also protect any other entry point."""

    category = forms.ModelChoiceField(queryset=LeaveCategory.objects.filter(is_active=True),
                                      empty_label=None, widget=forms.RadioSelect)
    start_date = forms.DateField(widget=DateInput())
    end_date = forms.DateField(widget=DateInput())
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 4, "maxlength": 1500}), max_length=1500,
                             help_text="Explain briefly why you need leave.")
    contact_phone = forms.CharField(max_length=20, required=False, label="Contact number during leave")
    address_during_leave = forms.CharField(max_length=250, required=False, label="Address during leave")
    event_name = forms.CharField(max_length=200, required=False, label="Event name")
    event_organizer = forms.CharField(max_length=200, required=False, label="Organiser / host institution")
    event_venue = forms.CharField(max_length=200, required=False, label="Venue")
    event_purpose = forms.CharField(max_length=300, required=False, label="Purpose of attending")
    ta_assignment = forms.ModelChoiceField(queryset=TAAssignment.objects.none(), required=False,
                                           label="TA assignment affected")
    substitute = forms.ModelChoiceField(queryset=User.objects.filter(is_active=True, profile__is_ta_scholar=True),
                                        required=False, label="Substitute TA")
    documents = MultipleFileField(required=False, label="Supporting documents")
    document_description = forms.CharField(max_length=200, required=False, label="Document description")
    declaration = forms.BooleanField(
        label="I confirm that the information given is correct and I will follow the institute's leave rules.")

    def __init__(self, *args, scholar=None, **kwargs):
        super().__init__(*args, **kwargs)
        if scholar is not None:
            # Validation of ownership happens in the service; this keeps the choice list sensible.
            self.fields["ta_assignment"].queryset = TAAssignment.objects.filter(scholar=scholar, is_active=True)
        self.fields["substitute"].label_from_instance = lambda u: u.get_full_name() or u.username

    def clean_reason(self):
        return self.cleaned_data["reason"].strip()


class DecisionForm(forms.Form):
    action = forms.ChoiceField(choices=[("RECOMMEND", "Recommend"), ("APPROVE", "Approve"), ("REJECT", "Reject")])
    comments = forms.CharField(widget=forms.Textarea(attrs={"rows": 3, "maxlength": 1000}), required=False,
                               max_length=1000)


class WithdrawForm(forms.Form):
    reason = forms.CharField(max_length=300, required=False)
