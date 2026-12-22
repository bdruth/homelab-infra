def fromdateiso8601offset
  : capture
    ( "^"
    + "(?<datetime>[-:0-9T]{19})"
    + "(?<subseconds>\\.[0-9]+)?" # optional
    + "(?<offset_sign>[-+])"
    + "(?<offset_hours>[0-9]{2})"
    + ":?"
    + "(?<offset_minutes>[0-9]{2})"
    + "$"
    )

  | .datetime += "Z"
  | .subseconds //= 0
  | .offset_sign += "1" # string math ftw

  | (.subseconds, .offset_sign, .offset_hours, .offset_minutes) |= tonumber

  | (.datetime | fromdateiso8601)
  + ( ( .offset_hours * 3600
      + .offset_minutes * 60
      )
    * (.offset_sign * -1)
    )
  - (now | gmtime | mktime - (now | trunc))
  + .subseconds;
