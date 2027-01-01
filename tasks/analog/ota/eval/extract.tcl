drc off
gds read ota.gds
load ota
select top cell
expand
drc style drc(full)
drc on
drc check
drc catchup
set issues [drc listall why]
set fh [open violations.tsv w]
dict for {why boxes} $issues {
    foreach rect $boxes {
        puts $fh "$why\t$rect"
    }
}
close $fh
extract all
ext2spice lvs
ext2spice -o layout.spice
ext2spice cthresh 0
ext2spice -o extracted.spice
quit -noprompt
