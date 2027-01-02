"""Screen the fixed release on the 5090 with no LoRA or training."""
from pathlib import Path
import s7_dataset_screen as screen
from s7_dataset_screen import digest, check as require

TAG="rtmed_s9_1600"
LOG=Path("logs/rtx5090_v1")/TAG
DATA=Path("data/processed/rtx5090_v1")/TAG
MANIFEST="3ffcad7f1079aa6ffb52e25362ad3da4d5ed4f5a2973c9f3377537da7ee125f5"
EVIDENCE="187395d1e38329715e14f617c32347f342bf103d364804313b7604621f5af8c4"

if __name__=="__main__":
    screen.MANIFEST,screen.OUT,screen.ROOT=MANIFEST,LOG,DATA
    screen.run()
