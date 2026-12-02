fn main() {
    // The AVR linker reads this script directly, outside rustc's dependency scanner.
    println!("cargo:rerun-if-changed=attiny1616.ld");
}
