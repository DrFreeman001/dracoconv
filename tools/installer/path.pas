// Entrées du PATH de l'utilisateur : fonctions sans effet de bord, vérifiées par tests/test_installer_path.py.

function SamePathEntry(const A, B: string): Boolean;
begin
  Result := CompareText(RemoveBackslash(Trim(A)), RemoveBackslash(Trim(B))) = 0;
end;

// Retire de Paths les entrées égales à Dir, où qu'elles soient ; les autres restent telles quelles.
// Found dit si une entrée a été trouvée.
function WithoutPathEntry(const Paths, Dir: string; var Found: Boolean): string;
var
  Rest, Entry: string;
  P: Integer;
  First: Boolean;
begin
  Result := '';
  Found := False;
  First := True;
  Rest := Paths + ';';
  P := Pos(';', Rest);
  while P > 0 do
  begin
    Entry := Copy(Rest, 1, P - 1);
    Delete(Rest, 1, P);
    if SamePathEntry(Entry, Dir) then
      Found := True
    else
    begin
      if not First then
        Result := Result + ';';
      Result := Result + Entry;
      First := False;
    end;
    P := Pos(';', Rest);
  end;
end;
