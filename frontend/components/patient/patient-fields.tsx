import { useId, type ReactNode } from "react";

import { Field } from "@/components/auth/field";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { FIELD_LABELS, LENGTHS, type PatientField, type PatientForm, type PatientProblems } from "@/lib/patient/form";
import { cn } from "@/lib/utils";

function Labelled({
  field,
  problem,
  className,
  children,
}: {
  field: PatientField;
  problem: string | undefined;
  className?: string;
  children: (props: { id: string; "aria-invalid"?: true; "aria-describedby"?: string }) => ReactNode;
}) {
  const id = useId();
  return (
    <div className={cn("grid content-start gap-1.5", className)}>
      <Label htmlFor={id}>{FIELD_LABELS[field]}</Label>
      {children(problem ? { id, "aria-invalid": true, "aria-describedby": `${id}-error` } : { id })}
      {problem ? (
        <p id={`${id}-error`} className="text-xs text-error">
          {problem}
        </p>
      ) : null}
    </div>
  );
}

/** The seven patient details, all optional, for the upload page and the report page (D207). */
export function PatientFields({
  form,
  problems,
  disabled,
  onChange,
}: {
  form: PatientForm;
  problems: PatientProblems;
  disabled?: boolean;
  onChange: (field: PatientField, value: string) => void;
}) {
  const text = (field: Exclude<PatientField, "sex" | "indication">) => ({
    label: FIELD_LABELS[field],
    value: form[field],
    error: problems[field],
    disabled,
    // The browser must not offer the details of an earlier patient.
    autoComplete: "off",
    onChange: (event: { target: { value: string } }) => onChange(field, event.target.value),
  });
  return (
    <div className="grid gap-x-4 gap-y-3 sm:grid-cols-2">
      <Field {...text("name")} maxLength={LENGTHS.name} />
      <Field {...text("patient_id")} maxLength={LENGTHS.patient_id} />
      <Field {...text("age")} inputMode="numeric" maxLength={3} />
      <Labelled field="sex" problem={problems.sex}>
        {(props) => (
          <Select
            {...props}
            className="h-9 w-full disabled:opacity-50"
            value={form.sex}
            disabled={disabled}
            onChange={(event) => onChange("sex", event.target.value)}
          >
            <option value="">Not given</option>
            <option value="female">Female</option>
            <option value="male">Male</option>
            <option value="other">Other</option>
          </Select>
        )}
      </Labelled>
      <Field {...text("referring_doctor")} maxLength={LENGTHS.referring_doctor} />
      <Field {...text("exam_date")} type="date" />
      <Labelled field="indication" problem={problems.indication} className="sm:col-span-2">
        {(props) => (
          <textarea
            {...props}
            rows={2}
            maxLength={LENGTHS.indication}
            value={form.indication}
            disabled={disabled}
            autoComplete="off"
            onChange={(event) => onChange("indication", event.target.value)}
            className={cn(
              "w-full min-w-0 rounded-md border border-border-strong bg-surface px-3 py-2 text-sm text-text",
              "disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-error",
              "focus-visible:border-focus focus-visible:outline-1 focus-visible:outline-offset-0",
            )}
          />
        )}
      </Labelled>
    </div>
  );
}
