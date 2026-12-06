#!/bin/bash
# Downloads each RID package, processes it, deletes the zip.
OUT=/home/claude/rid
mkdir -p $OUT/inv $OUT/txt $OUT/zips $OUT/log
LIST=/home/claude/dl/rid_list.txt
one() {
  s=$1; fid=$2; name=$3
  pkg=${name%.zip}
  [ -f $OUT/inv/$pkg.json ] && return
  z=$OUT/zips/$name
  for try in 1 2 3; do
    curl -sS -L --retry 3 -o "$z" "https://txdot.app.box.com/index.php?rm=box_download_shared_file&shared_name=$s&file_id=$fid" && unzip -tqq "$z" >/dev/null 2>&1 && break
    echo "retry $try $name" >> $OUT/log/errors.txt
  done
  python3 -I /home/claude/scripts/proc.py "$z" "$pkg" $OUT >> $OUT/log/progress.txt 2>> $OUT/log/errors.txt
  rm -f "$z"
}
export -f one; export OUT
awk '{print $1, $2, $3}' $LIST | xargs -P 2 -n 3 bash -c 'one "$0" "$1" "$2"'
echo DONE >> $OUT/log/progress.txt
